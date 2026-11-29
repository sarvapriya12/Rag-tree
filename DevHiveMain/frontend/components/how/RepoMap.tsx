import { MAP } from "@/components/how/content";

// The diagram is drawn on a 960 x 420 grid. Colours and type sizes are classes in how.css, so both themes use tokens.
const COLUMNS = [
  { title: "Browser", x: 8, w: 150 },
  { title: "Next server", x: 196, w: 168 },
  { title: "FastAPI backend", x: 402, w: 340 },
  { title: "Data and services", x: 780, w: 172 },
];
const PAGES = ["Overview", "Ask", "Guide", "History", "People", "How it works"];
const SYNC_MODULES = ["scheduler", "sync_jobs", "github", "syncing", "indexing", "chunking", "summaries"];
// In the order a question meets them.
const ASK_MODULES = ["routes/memory", "answer_cache", "query", "expand", "retrieval", "rag", "rerank", "intent_model",
  "answers", "llm", "router", "providers", "local_models"];
const NEXT_ROUTES = [
  { name: "/api/backend", note: "adds session token", y: 44 },
  { name: "/api/session", note: "sign in and out", y: 112 },
  { name: "/api/github", note: "connect GitHub", y: 180 },
];
const SERVICES = [
  { name: "GitHub", note: "read only", y: 44 },
  { name: "Groq and Gemini", note: "outside AI, optional", y: 104 },
  { name: "Ollama", note: "local AI, optional", y: 164 },
  { name: "Supabase", note: "sign-in, optional", y: 224 },
  { name: "SQLite or Postgres", note: "all DevHive data", y: 324, h: 60 },
];
const DESCRIPTION = "Four columns, left to right. The browser shows the six pages. The Next server passes calls to the backend with your session token and handles sign-in. The FastAPI backend has routes, permissions, the sync modules and the ask modules. It stores data in SQLite or Postgres, reads GitHub, and calls Groq, Gemini, Ollama and Supabase when they are set up. The table below lists every part.";

/** The repository map: an inline SVG for sighted readers and, right under it, a table with the same parts, what they do
 *  and where they live. The table is the accessible version (the SVG is an image to a screen reader) and the only
 *  version on a phone. */
export default function RepoMap() {
  return <div className="map">
    <div className="map__scroll" role="region" aria-label="Repository map diagram, scrolls sideways when the window is narrow" tabIndex={0}>
      <svg className="map__svg" viewBox="0 0 960 420" width="100%" role="img" aria-labelledby="map-title map-desc">
        <title id="map-title">Repository map</title>
        <desc id="map-desc">{DESCRIPTION}</desc>
        <defs>
          <marker id="map-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">
            <path className="map__tip" d="M0 0L10 5L0 10z" />
          </marker>
        </defs>
        {COLUMNS.map(column => <g key={column.title}>
          <text className="map__heading" x={column.x + 4} y="22">{column.title}</text>
          <rect className="map__panel" x={column.x} y="34" width={column.w} height="372" rx="8" />
        </g>)}

        {/* Browser */}
        <rect className="map__box" x="18" y="44" width="130" height="170" rx="6" />
        <text className="map__title" x="30" y="66">Pages</text>
        {PAGES.map((page, i) => <text key={page} className="map__label" x="30" y={88 + i * 20}>{page}</text>)}
        <rect className="map__box" x="18" y="224" width="130" height="56" rx="6" />
        <text className="map__title" x="30" y="246">Account</text>
        <text className="map__note" x="30" y="264">and sign-in screens</text>

        {/* Next server */}
        {NEXT_ROUTES.map(item => <g key={item.name}>
          <rect className="map__box" x="206" y={item.y} width="148" height="60" rx="6" />
          <text className="map__name" x="218" y={item.y + 24}>{item.name}</text>
          <text className="map__note" x="218" y={item.y + 44}>{item.note}</text>
        </g>)}

        {/* FastAPI backend */}
        <rect className="map__box" x="412" y="44" width="320" height="60" rx="6" />
        <text className="map__name" x="424" y="66">routes</text>
        <text className="map__note" x="424" y="84">auth, projects, people, repositories,</text>
        <text className="map__note" x="424" y="98">memory, questions, history</text>
        <rect className="map__box" x="412" y="112" width="320" height="30" rx="6" />
        <text className="map__name" x="424" y="132">permissions</text>
        <text className="map__note" x="526" y="132">who may do what</text>
        <rect className="map__box" x="412" y="150" width="150" height="248" rx="6" />
        <text className="map__title" x="424" y="172">Sync</text>
        {SYNC_MODULES.map((name, i) => <text key={name} className="map__name" x="424" y={194 + i * 22}>{name}</text>)}
        <rect className="map__box" x="572" y="150" width="160" height="248" rx="6" />
        <text className="map__title" x="584" y="172">Ask</text>
        {ASK_MODULES.map((name, i) => <text key={name} className="map__name" x="584" y={192 + i * 16.4}>{name}</text>)}

        {/* Data and services */}
        {SERVICES.map(item => <g key={item.name}>
          <rect className="map__box" x="790" y={item.y} width="152" height={item.h ?? 52} rx="6" />
          <text className="map__title" x="802" y={item.y + 22}>{item.name}</text>
          <text className="map__note" x="802" y={item.y + 40}>{item.note}</text>
        </g>)}

        {/* Calls: browser to the Next server to the routes, and out to the services */}
        <g className="map__links" fill="none">
          <path d="M148 74H205" markerEnd="url(#map-arrow)" />
          <path d="M354 74H411" markerEnd="url(#map-arrow)" />
          <path d="M742 70H789" markerEnd="url(#map-arrow)" />
          <path d="M742 130H789" markerEnd="url(#map-arrow)" />
          <path d="M742 190H789" markerEnd="url(#map-arrow)" />
          <path d="M742 250H789" markerEnd="url(#map-arrow)" />
          <path d="M742 354H789" markerEnd="url(#map-arrow)" />
        </g>
      </svg>
    </div>

    <table className="map-table">
      <caption>Repository map as a table</caption>
      <thead>
        <tr>
          <th scope="col">Part</th>
          <th scope="col">What it does</th>
          <th scope="col" className="map-table__where">Where</th>
        </tr>
      </thead>
      {MAP.map(group => <tbody key={group.title}>
        <tr><th scope="rowgroup" colSpan={3} className="map-table__group">{group.title}</th></tr>
        {group.rows.map(row => <tr key={row.part}>
          <th scope="row" className="map-table__part"><code>{row.part}</code></th>
          {/* On a phone the "Where" column is hidden and the path sits under the description instead. */}
          <td>{row.does}<code className="map-table__path">{row.where}</code></td>
          <td className="map-table__where"><code>{row.where}</code></td>
        </tr>)}
      </tbody>)}
    </table>
  </div>;
}
