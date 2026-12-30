const NAMES: Record<string, string> = {
  search_document: "Search documents",
};

export const toolName = (name: string) => NAMES[name] ?? name;
