const NAMES: Record<string, string> = {
  search_document: "Search documents",
  run_python: "Analyze with Python",
};

export const toolName = (name: string) => NAMES[name] ?? name;
