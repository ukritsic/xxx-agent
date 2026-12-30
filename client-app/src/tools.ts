const NAMES: Record<string, string> = {
  search_document: "Search documents",
  run_python: "Analyze with Python",
  show_rows: "Show matching rows",
  web_search: "Search the web",
  web_fetch: "Read a web page",
  save_report: "Save report",
};

export const toolName = (name: string) => NAMES[name] ?? name;
