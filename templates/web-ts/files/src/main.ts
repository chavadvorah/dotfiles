import "./style.css";
import { greet } from "./{{ident}}";

const app = document.querySelector<HTMLElement>("#app");
if (app) {
    app.textContent = greet("{{name}}");
}
