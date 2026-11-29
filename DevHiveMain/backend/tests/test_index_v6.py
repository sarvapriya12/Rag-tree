import json
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("DEVHIVE_SECRET", "testing-secret-at-least-32-characters-long")
os.environ.setdefault("DEVHIVE_DATABASE_URL", "sqlite://")  # the import-time app must never open a real database

from sqlalchemy import select
from app import indexing, rag, summaries
from app.chunking import (chunk_signature, chunk_source, definitions, file_purpose, header_label, is_boilerplate)
from app.config import Settings
from app.indexing import embed_text
from app.models import FileChunk, FileMeta, FolderSummary, RepoGuide, Repository, Symbol, User
from app.retrieval import folder_digests, select_per_folder
from app.summaries import extractive_file_summary, file_importance
import test_insights as base
import test_providers as prov
from test_retrieval import file_chunk

SECRET = base.SECRET

FILLER = [f"    int value{i} = {i};" for i in range(40)]
COMMENTED = "\n".join([*FILLER, "", "// Computes the area of a rectangle.", "// Both sides are in pixels.",
                       "// The result is never negative.", "// Callers must pass finite values.",
                       "// See the geometry notes for units.", "double area(double w, double h)", "{",
                       *[f"    double part{i} = w * h + {i};" for i in range(12)], "    return w * h;", "}"])


class ChunkingTest(unittest.TestCase):
    def test_a_definition_keeps_the_comment_above_it(self):
        chunks = chunk_source("geometry.cpp", COMMENTED)
        holder = next(c for c in chunks if "double area(double w, double h)" in c.text)
        self.assertIn("// Computes the area of a rectangle.", holder.text)
        self.assertEqual(holder.symbol, "area")

    def test_text_is_still_exactly_the_lines_of_the_file(self):
        lines = COMMENTED.splitlines()
        for chunk in chunk_source("geometry.cpp", COMMENTED):
            self.assertEqual(chunk.text, "\n".join(lines[chunk.start_line - 1:chunk.end_line]))

    def test_a_chunk_inside_a_long_function_records_the_function_head(self):
        long_function = "\n".join(["void cartoonifyImage(Mat srcColor, Mat dst)", "{",
                                   *[f"    int step{i} = {i};" for i in range(90)], "}"])
        chunks = chunk_source("cartoon.cpp", long_function)
        self.assertIsNone(chunks[0].signature)
        later = [c for c in chunks[1:] if c.signature]
        self.assertTrue(later)
        for chunk in later:
            self.assertEqual(chunk.symbol, "cartoonifyImage")
            self.assertEqual(chunk.signature, "void cartoonifyImage(Mat srcColor, Mat dst)")
        label = header_label(later[0])
        self.assertEqual(label, " :: cartoonifyImage (cont.) - void cartoonifyImage(Mat srcColor, Mat dst)")
        self.assertEqual(chunk_signature(f"cartoon.cpp{label}\ncode"), later[0].signature)
        self.assertIsNone(chunk_signature("cartoon.cpp :: cartoonifyImage\ncode"))

    def test_python_methods_are_named_by_their_class_and_helpers_stay_with_their_parent(self):
        source = ('"""Loads and caches settings."""\nimport os\n\n\nclass Store:\n    """A store."""\n\n'
                  '    # Read one value.\n    @staticmethod\n    def load(key):\n        return 1\n\n'
                  '    def save(self, key):\n        def inner():\n            pass\n        return 2\n\n\ndef top():\n    return 3\n')
        found = {d.name: d for d in definitions("store.py", source)}
        self.assertEqual(set(found), {"Store", "Store.load", "Store.save", "top"})
        self.assertEqual(found["Store"].kind, "class")
        self.assertEqual(found["Store.load"].kind, "function")
        self.assertLess(found["Store.load"].end_line, found["Store.save"].start_line)
        self.assertEqual(found["top"].start_line, 19)

    def test_more_languages_have_symbols(self):
        cases = {
            "server.go": ("package main\n\nfunc (s *Server) Handle(w http.ResponseWriter) {\n}\n\ntype Server struct {\n}\n", {"Handle", "Server"}),
            "lib.rs": ("pub struct Config {}\n\nimpl Config {\n    pub fn run(&self) {}\n}\n", {"Config", "run"}),
            "router.rb": ("class Router\n  def call(env)\n  end\nend\n", {"Router", "call"}),
            "page.php": ("<?php\nclass Page {\n    public function render() {}\n}\n", {"Page", "render"}),
            "view.swift": ("struct View {\n    func draw() {}\n}\n", {"View", "draw"}),
            "README.md": ("# Cartoonifier\n\nIntro.\n\n## Install\n\nSteps.\n", {"Cartoonifier", "Install"}),
        }
        for path, (source, expected) in cases.items():
            self.assertTrue(expected <= {d.name for d in definitions(path, source)}, path)

    def test_a_markdown_heading_ends_where_the_next_one_of_its_level_starts(self):
        found = {d.name: d for d in definitions("README.md", "# A\n\ntext\n\n## B\n\nmore\n\n# C\n\nend\n")}
        self.assertEqual((found["A"].start_line, found["A"].end_line), (1, 7))
        self.assertEqual(found["B"].kind, "heading")
        self.assertEqual(found["C"].start_line, 9)

    def test_licence_banners_and_import_lists_are_boilerplate(self):
        self.assertTrue(is_boilerplate("/*\n * Copyright (c) 2012\n * Licensed under the MIT License\n */\n"))
        self.assertTrue(is_boilerplate('#include "a.h"\n#include <b>\n#include <c>\n'))
        self.assertTrue(is_boilerplate("import os\nfrom x import y\nimport sys\n"))
        self.assertTrue(is_boilerplate("\n\n"))
        self.assertFalse(is_boilerplate('#include "a.h"\n#include <b>\n'))
        self.assertFalse(is_boilerplate("// Detects faces in a frame.\nint detect() { return 1; }\n"))
        self.assertFalse(is_boilerplate("/* helper */\nint x = 1;\n"))

    def test_the_first_chunk_of_a_licensed_file_is_flagged(self):
        source = "/*\n * Copyright (c) 2012 Someone\n * Licensed under the MIT License\n */\n" + "\n".join(
            ["", *[f"int value{i} = {i};" for i in range(40)]])
        chunks = chunk_source("a.cpp", source)
        self.assertFalse(chunks[-1].boilerplate)

    def test_what_a_file_says_about_itself(self):
        self.assertEqual(file_purpose("a.py", '"""Loads and caches user settings."""\nimport os\n'), "Loads and caches user settings.")
        self.assertEqual(file_purpose("a.py", '"""\nLoads and caches user settings.\n\nMore detail.\n"""\n'), "Loads and caches user settings.")
        licensed = "/*\n * Copyright (c) 2012\n * Licensed under the MIT License\n */\n#include <a>\n\n// Detects faces in a frame.\nint detect();\n"
        self.assertEqual(file_purpose("d.cpp", licensed), "Detects faces in a frame.")
        self.assertIsNone(file_purpose("d.cpp", "/* Copyright 2012 all rights reserved */\nint x;"))
        self.assertEqual(file_purpose("README.md", "# Cartoonifier\n\nTurns video into cartoons."), "Cartoonifier")


class ImportanceTest(unittest.TestCase):
    def test_files_named_for_their_folder_or_used_by_others_matter_more(self):
        named = file_importance("Chapter1_AndroidCartoonifier/cartoon.cpp", 120, 0, 0)
        plain = file_importance("Chapter1_AndroidCartoonifier/ImageUtils.cpp", 120, 0, 0)
        used = file_importance("Chapter1_AndroidCartoonifier/ImageUtils.cpp", 120, 3, 0)
        entry = file_importance("app/main.py", 40, 0, 0)
        self.assertGreater(named, plain)
        self.assertGreater(used, plain)
        self.assertGreater(entry, plain)

    def test_tests_documents_headers_and_stubs_matter_less(self):
        base_score = file_importance("src/engine.py", 80, 0, 0)
        self.assertLess(file_importance("tests/test_engine.py", 80, 0, 2), base_score)
        self.assertLess(file_importance("docs/engine.md", 80, 0, 1), base_score)
        self.assertLess(file_importance("src/engine.h", 80, 0, 0), base_score)
        self.assertLess(file_importance("src/empty.py", 2, 0, 0), base_score)

    def test_a_header_is_not_made_important_by_being_included(self):
        self.assertLessEqual(file_importance("src/detect.h", 30, 5, 0), file_importance("src/detect.cpp", 30, 0, 0))
        self.assertTrue(0.0 <= file_importance("a/b.py", 100, 50, 0) <= 1.0)

    def test_a_summary_says_what_the_file_is_for_and_what_it_defines(self):
        self.assertEqual(extractive_file_summary("Finds faces", ["detect", "draw", "detect"]), "Finds faces. Defines detect, draw.")
        self.assertEqual(extractive_file_summary(None, []), "")


class RepresentativeTest(unittest.TestCase):
    PROFILE = {"per_folder": 1, "per_file_in_folder": 1}

    def rows(self):
        banner = file_chunk(1, "Ch1/a.cpp", 1, 5, None, body="/* Copyright 2012 */")
        banner.boilerplate = True
        real = file_chunk(2, "Ch1/a.cpp", 4, 30, "work", segment=1)
        other = file_chunk(3, "Ch1/zeta.cpp", 1, 25, "other")
        return [banner, real, other]

    def test_a_folder_nobody_asked_about_is_not_represented_by_a_licence_banner(self):
        banner, real, _ = self.rows()
        seeds, _, _ = select_per_folder([], [banner, real], {}, [], self.PROFILE, broad=True)
        self.assertEqual([(s.path, s.symbol) for s in seeds], [("Ch1/a.cpp", "work")])

    def test_the_most_important_file_stands_for_its_folder(self):
        seeds, _, _ = select_per_folder([], self.rows(), {}, [], self.PROFILE, broad=True,
                                        importance={"Ch1/a.cpp": 0.3, "Ch1/zeta.cpp": 0.8})
        self.assertEqual(seeds[0].path, "Ch1/zeta.cpp")

    def test_folder_summaries_replace_the_readme_snippet_in_the_digest(self):
        rows = [file_chunk(1, "Ch1/README.txt", 1, 3, None, body="Some readme words here")]
        profile = {"readme_chars": 80, "digest_chars": 1200, "evidence_chars": 5000}
        plain = folder_digests(rows, [], {}, {}, profile)
        self.assertIn("README: Some readme words here", plain["text"])
        described = folder_digests(rows, [], {}, {}, profile, {"Ch1": "Turns video into cartoons."})
        self.assertIn("About: Turns video into cartoons.", described["text"])
        self.assertTrue(described["folders"][0]["summarized"])


class EmbeddingTextTest(unittest.TestCase):
    def test_context_is_added_to_what_is_embedded_but_not_to_the_stored_body(self):
        body = "src/a.py :: load\ndef load():\n    return 1"
        self.assertEqual(embed_text(body, None), body)
        self.assertEqual(embed_text(body, "Loads settings."),
                         "src/a.py :: load\nAbout this file: Loads settings.\ndef load():\n    return 1")

    def test_the_index_version_changed_with_the_chunking(self):
        self.assertEqual(rag.embedding_profile(Settings("sqlite://", SECRET)), "lexical-v6")
        self.assertEqual(rag.embedding_profile(Settings("sqlite://", SECRET, embedding_model="m")), "semantic-v6:m")


class IndexedBranchTest(base.InsightBase):
    def test_sync_records_symbols_importance_summaries_and_a_guide(self):
        with self.app.state.session_factory() as db:
            names = {(s.name, s.short, s.start_line) for s in db.execute(select(Symbol)).scalars()}
            self.assertIn(("detectFaces", "detectfaces", 4), names)
            self.assertIn("drawBoxes", {n for n, _, _ in names})
            meta = {m.path: m for m in db.execute(select(FileMeta)).scalars()}
            self.assertEqual(set(meta), {"src/detect.cpp", "src/detect.h"})
            cpp = meta["src/detect.cpp"]
            self.assertEqual(cpp.purpose, "Detects faces in a frame using a Haar cascade.")
            self.assertEqual(cpp.summary, "Detects faces in a frame using a Haar cascade. Defines detectFaces, drawBoxes.")
            self.assertEqual(cpp.summary_source, "extractive")
            self.assertGreater(cpp.importance, meta["src/detect.h"].importance)
            chunks = db.execute(select(FileChunk).where(FileChunk.path == "src/detect.cpp")).scalars().all()
            self.assertTrue(all(c.context == cpp.purpose for c in chunks))
            self.assertTrue(all(c.boilerplate is False for c in chunks))
            self.assertTrue(any("(cont.) - int detectFaces(Mat frame, Mat gray)" in c.body.split("\n", 1)[0] for c in chunks))
            guide = db.get(RepoGuide, (self.repo_id, "main"))
            self.assertEqual(guide.source, "extractive")
            self.assertEqual(json.loads(guide.reading_json)[0]["path"], "src/detect.cpp")
            folder = db.get(FolderSummary, (self.repo_id, "main", "src"))
            self.assertIn("detect.cpp: Detects faces", folder.summary)

    def test_the_guide_endpoint_returns_the_overview_and_reading_order(self):
        guide = self.client.get(f"/repositories/{self.repo_id}/guide", headers=self.owner_headers,
                                params={"branch": "main"}).json()
        self.assertTrue(guide["available"])
        self.assertEqual(guide["source"], "extractive")
        self.assertEqual(guide["reading_order"][0]["path"], "src/detect.cpp")
        self.assertTrue(guide["reading_order"][0]["github_url"].endswith("/src/detect.cpp"))
        self.assertEqual(guide["folders"][0]["folder"], "src")

    def test_the_guide_is_private_and_empty_for_a_branch_that_was_never_synced(self):
        _, outsider = self.register("outsider@example.com", "Outsider")
        self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/guide", headers=outsider,
                                         params={"branch": "main"}).status_code, 404)
        other = self.client.get(f"/repositories/{self.repo_id}/guide", headers=self.owner_headers,
                                params={"branch": "feature/work"}).json()
        self.assertFalse(other["available"])
        self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/guide", headers=self.owner_headers,
                                         params={"branch": "bad..branch"}).status_code, 422)

    def test_a_named_definition_is_found_even_when_its_chunk_is_named_after_a_neighbour(self):
        answer = self.client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                  json={"branch": "main", "message": "Where is drawBoxes defined?", "depth": "low"}).json()
        top = answer["files"][0]
        self.assertEqual(top["path"], "src/detect.cpp")
        self.assertIn("void drawBoxes(Mat frame)", answer["answer"])

    def test_unchanged_files_reuse_their_embeddings_on_the_next_index(self):
        with self.app.state.session_factory() as db:
            repo = db.get(Repository, self.repo_id)
            seen = []
            real = indexing.embed_many

            def counting(texts, settings):
                seen.extend(texts)
                return real(texts, settings)

            with patch.object(indexing, "embed_many", counting):
                indexing.index_branch_files(db, Settings(self.db_url, SECRET), base.InsightGitHub("t"), repo, "main",
                                            "e" * 40, base.SHA)
            self.assertEqual(seen, [])  # same code, same context: nothing re-embedded
            self.assertEqual({c.head_sha for c in db.execute(select(FileChunk)).scalars()}, {"e" * 40})


class SummaryPassTest(base.InsightBase):
    def setUp(self):
        super().setUp()
        self.settings = Settings(self.db_url, SECRET, groq_api_key=prov.GROQ_KEY, groq_tpm=60000, summaries_enabled=True)

    def model(self, url, **kwargs):
        prompt = kwargs["json"]["messages"][1]["content"]
        if prompt.startswith("Folders:"):
            text = "OVERVIEW: A small face detector library.\nREAD: src/detect.cpp | Start with the detector.\nREAD: not/a/file | ignored"
        elif prompt.startswith("### src\n"):
            text = "src | Face detection code."
        else:
            text = "src/detect.cpp | Finds faces in a video frame.\nsrc/unknown.cpp | ignored"
        return prov.reply(text)

    def run_pass(self, **extra):
        with self.app.state.session_factory() as db, patch("app.providers.httpx.post", side_effect=self.model) as post:
            settings = Settings(self.db_url, SECRET, groq_api_key=prov.GROQ_KEY, groq_tpm=60000, **extra)
            outcome = summaries.upgrade(db, settings, db.get(User, self.owner["id"]), db.get(Repository, self.repo_id), "main")
            db.commit()
        return outcome, post

    def test_a_model_rewrites_the_file_folder_and_guide_text(self):
        outcome, post = self.run_pass()
        self.assertEqual((outcome["files"], outcome["folders"], outcome["guide"], outcome["calls"]), (1, 1, True, 3))
        with self.app.state.session_factory() as db:
            meta = db.get(FileMeta, (self.repo_id, "main", "src/detect.cpp"))
            self.assertEqual((meta.summary, meta.summary_source), ("Finds faces in a video frame.", "ai"))
            self.assertEqual(db.get(FileMeta, (self.repo_id, "main", "src/detect.h")).summary_source, "extractive")
            folder = db.get(FolderSummary, (self.repo_id, "main", "src"))
            self.assertEqual((folder.summary, folder.source), ("Face detection code.", "ai"))
            guide = db.get(RepoGuide, (self.repo_id, "main"))
            self.assertEqual(guide.source, "ai")
            self.assertEqual(guide.overview, "A small face detector library.")
            self.assertEqual([item["path"] for item in json.loads(guide.reading_json)], ["src/detect.cpp"])
        self.assertEqual(self.client.get(f"/repositories/{self.repo_id}/guide", headers=self.owner_headers,
                                         params={"branch": "main"}).json()["source"], "ai")

    def test_model_written_summaries_survive_a_reindex_of_unchanged_code(self):
        self.run_pass()
        with self.app.state.session_factory() as db:
            indexing.index_branch_files(db, Settings(self.db_url, SECRET), base.InsightGitHub("t"),
                                        db.get(Repository, self.repo_id), "main", "f" * 40, base.SHA, force=True)
            db.commit()
            self.assertEqual(db.get(FileMeta, (self.repo_id, "main", "src/detect.cpp")).summary_source, "ai")
            self.assertEqual(db.get(RepoGuide, (self.repo_id, "main")).source, "ai")
            self.assertEqual(db.get(FolderSummary, (self.repo_id, "main", "src")).source, "ai")

    def test_the_digest_uses_the_folder_summary_once_a_model_wrote_it(self):
        self.run_pass()
        answer = self.client.post(f"/repositories/{self.repo_id}/chat", headers=self.owner_headers,
                                  json={"branch": "main", "message": "What does each folder do?", "depth": "low"}).json()
        self.assertIn("About: Face detection code.", answer["outline"]["text"])

    def test_without_a_key_or_over_the_daily_allowance_nothing_is_called(self):
        with self.app.state.session_factory() as db, patch("app.providers.httpx.post") as post:
            outcome = summaries.upgrade(db, Settings(self.db_url, SECRET), db.get(User, self.owner["id"]),
                                        db.get(Repository, self.repo_id), "main")
        self.assertEqual(outcome["calls"], 0)
        post.assert_not_called()
        with self.app.state.session_factory() as db:
            from app import usage
            repo = db.get(Repository, self.repo_id)
            usage.record(db, repo.project_id, {"groq": {"tokens": 500, "calls": 1}})
            db.commit()
        outcome, post = self.run_pass(workspace_daily_tokens=100)
        self.assertEqual(outcome["calls"], 0)
        post.assert_not_called()

    def test_a_reply_that_leaks_a_key_is_discarded_and_the_extractive_text_stays(self):
        leaking = lambda url, **kwargs: prov.reply("src/detect.cpp | uses key " + prov.GROQ_KEY)  # noqa: E731
        with self.app.state.session_factory() as db, patch("app.providers.httpx.post", side_effect=leaking):
            outcome = summaries.upgrade(db, self.settings, db.get(User, self.owner["id"]), db.get(Repository, self.repo_id), "main")
            db.commit()
        self.assertEqual(outcome["files"], 0)
        with self.app.state.session_factory() as db:
            self.assertEqual(db.get(FileMeta, (self.repo_id, "main", "src/detect.cpp")).summary_source, "extractive")

    def test_the_background_pass_is_off_unless_enabled_and_runs_once_per_branch(self):
        factory = self.app.state.session_factory
        self.assertIsNone(summaries.schedule_upgrade(factory, Settings(self.db_url, SECRET, groq_api_key=prov.GROQ_KEY),
                                                     self.owner["id"], self.repo_id, "main"))
        with patch("app.providers.httpx.post", side_effect=self.model):
            thread = summaries.schedule_upgrade(factory, self.settings, self.owner["id"], self.repo_id, "main")
            thread.join(timeout=30)
        with factory() as db:
            self.assertEqual(db.get(RepoGuide, (self.repo_id, "main")).source, "ai")
        self.assertEqual(summaries._RUNNING, set())


if __name__ == "__main__":
    unittest.main()
