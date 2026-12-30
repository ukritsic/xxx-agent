const NAMES: Record<string, string> = {
  search_document: "Search documents",
  run_python: "Analyze with Python",
  save_report: "Save report",
};

export const toolName = (name: string) => NAMES[name] ?? name;
