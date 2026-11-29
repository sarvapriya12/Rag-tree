import type { Answer } from "@/types";

export type StatusNote = { tone: "ok" | "warn"; text: string };

const PROVIDER_NAME = { groq: "Groq", gemini: "Gemini", nvidia: "NVIDIA NIM", ollama: "the local model" } as const;

/** One sentence about how the AI took part in an answer, or null when there is nothing worth saying. */
export function statusNote(answer: Answer): StatusNote | null {
  // With nothing retrieved there is nothing to explain, so the AI status would only confuse.
  if (!answer.files?.length && !answer.citations?.length && !answer.snippets?.length && !answer.team?.length) return null;
  switch (answer.llm_status) {
    case "ok": {
      const saved = answer.cached ? "Saved answer, reused because nothing changed. " : "";
      if (answer.llm_provider === "ollama") return { tone: "ok", text: `${saved}Explained on this machine by the local model. Check it against the cited code.` };
      return { tone: "ok", text: `${saved}Explained by ${answer.llm_provider ? PROVIDER_NAME[answer.llm_provider] : "AI"}. Check it against the cited code.` };
    }
    case "uncited": return { tone: "warn", text: "This answer cites none of the evidence. Check it against the code on the right." };
    case "workspace_off": return { tone: "warn", text: "This workspace sends no code to outside AI, so this is a summary of the code found." };
    case "partial": return { tone: "warn", text: "The final write-up could not finish, so this shows the summaries for each folder instead." };
    case "rate_limited": return { tone: "warn", text: "The AI is busy right now. This is a summary of the code that was found; ask again in a minute for a full explanation." };
    case "unavailable": return { tone: "warn", text: "The AI could not answer just now. Showing a summary of the code that was found instead." };
    case "no_safe_evidence": return { tone: "warn", text: "Nothing safe to send to the AI was found (secrets are never sent). Showing the code that was found instead." };
    case "budget_reached": return { tone: "warn", text: "This project has used its daily AI allowance, so this is a summary of the code that was found. AI explanations resume tomorrow (UTC)." };
    case "not_configured": return { tone: "warn", text: "No AI key is set, so this is a summary built from the code. Add a Groq, Gemini, or NVIDIA key on your Account page to get explanations." };
    default: return null;
  }
}
