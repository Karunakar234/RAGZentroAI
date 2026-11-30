import {
  Activity, BarChart3, Bot, BookOpen, Boxes, Brain, Cable, Coins, Database, FileSearch, FlaskConical,
  FolderKanban, GitBranch, History, Home, KeyRound, Layers, LibraryBig, type LucideIcon, MessagesSquare, Network,
  Plug, ScrollText, Settings, Shield, Sparkles, Terminal, Users, Workflow,
} from "lucide-react";

export interface NavItem {
  label: string;
  href: string;
  icon: LucideIcon;
  /** Milestone in which the module ships. `available` items are implemented today. */
  milestone: string;
  available: boolean;
}

export interface NavGroup {
  title: string;
  items: NavItem[];
}

const item = (label: string, href: string, icon: LucideIcon, milestone: string, available = false): NavItem => ({
  label, href, icon, milestone, available,
});

/** Feature-based navigation. Unavailable modules are shown (so the roadmap is visible) but not linked. */
export const NAVIGATION: NavGroup[] = [
  { title: "Workspace", items: [
    item("Home", "/", Home, "v0.1", true),
    item("AI Chat", "/chat", MessagesSquare, "v0.4", true),
    item("Playground", "/playground", Sparkles, "v0.2", true),
  ] },
  { title: "Knowledge", items: [
    item("Knowledge Bases", "/knowledge", LibraryBig, "v0.3", true),
    item("Document Explorer", "/documents", FileSearch, "v0.3", true),
    item("RAG Strategy Studio", "/rag-studio", Layers, "v0.15", true),
    item("Graph Explorer", "/graph", Network, "v0.9", true),
    item("Database Explorer", "/databases", Database, "v0.11", true),
  ] },
  { title: "Agents & Workflows", items: [
    item("Agent Runs", "/agents", Bot, "v0.8", true),
    item("Multi-Agent Workspace", "/multi-agent", Boxes, "v0.14", true),
    item("Workflow Builder", "/workflows", Workflow, "v0.16", true),
    item("Workflow Templates", "/workflow-templates", FolderKanban, "v0.16", true),
    item("Prompt Library", "/prompts", BookOpen, "v0.15", true),
    item("Memory", "/memory", Brain, "v0.13", true),
  ] },
  { title: "Models & Integrations", items: [
    item("Models & Providers", "/providers", Cable, "v0.2", true),
    item("Embeddings", "/embeddings", GitBranch, "v0.15", true),
    item("Connectors", "/connectors", Plug, "v0.12", true),
    item("MCP Tools", "/mcp", Terminal, "v0.12", true),
  ] },
  { title: "Quality & Operations", items: [
    item("Evaluation Studio", "/evaluation", FlaskConical, "v0.17", true),
    item("Execution History", "/executions", History, "v0.14", true),
    item("Monitoring", "/monitoring", Activity, "v0.19"),
    item("Cost & Tokens", "/costs", Coins, "v0.2", true),
  ] },
  { title: "Administration", items: [
    item("Developer Portal", "/developers", ScrollText, "v0.15", true),
    item("API Keys", "/api-keys", KeyRound, "v0.15", true),
    item("Team", "/team", Users, "v0.18"),
    item("Security & Audit", "/audit", Shield, "v0.18"),
    item("Analytics", "/analytics", BarChart3, "v0.19"),
    item("Settings", "/settings", Settings, "v0.15", true),
  ] },
];

export const RELEASES = [
  "v0.1", "v0.2", "v0.3", "v0.4", "v0.5", "v0.6", "v0.7", "v0.8", "v0.9", "v0.10",
  "v0.11", "v0.12", "v0.13", "v0.14", "v0.15", "v0.16", "v0.17", "v0.18", "v0.19", "v1.0",
] as const;

export const CURRENT_RELEASE = "v0.17";
