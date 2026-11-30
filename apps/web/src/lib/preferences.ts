/** Per-browser preferences (v0.15 Settings). Safe on the server and when storage is unavailable. */

const DEFAULT_MODEL_KEY = "ragz-default-model";

export function getDefaultModel(): string {
  if (typeof window === "undefined") return "";
  try {
    return localStorage.getItem(DEFAULT_MODEL_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setDefaultModel(id: string): void {
  try {
    if (id) localStorage.setItem(DEFAULT_MODEL_KEY, id);
    else localStorage.removeItem(DEFAULT_MODEL_KEY);
  } catch {
    /* storage unavailable */
  }
}

/** The model to preselect: the saved default when it is still available, else the first one. */
export function pickModel(available: string[], saved: string = getDefaultModel()): string {
  return saved && available.includes(saved) ? saved : (available[0] ?? "");
}
