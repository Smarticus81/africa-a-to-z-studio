import { createRoot } from "react-dom/client";
import { ChatStudio } from "./ChatStudio";

// Old storyboard bookmarks open the production studio.
const url = new URL(window.location.href);
if (url.searchParams.get("view") === "editor") {
  url.searchParams.delete("view");
  window.history.replaceState(null, "", url);
}
createRoot(document.getElementById("root")!).render(<ChatStudio />);
