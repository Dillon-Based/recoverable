import type { SiteData } from "./generated/site-data";
import "./fonts.css";
import "./style.css";
import { render, renderError, renderLoading } from "./render";

const DATA_FILE = "./data/site-data.json";
const root = document.getElementById("app");

async function load(app: HTMLElement): Promise<void> {
  renderLoading(app, "site-data.json");
  try {
    const response = await fetch(DATA_FILE);
    if (!response.ok) {
      renderError(app, "site-data.json", `HTTP ${response.status}`);
      return;
    }
    render(app, (await response.json()) as SiteData);
  } catch (error) {
    renderError(app, "site-data.json", error instanceof Error ? error.message : "request failed");
  }
}

if (root) void load(root);
