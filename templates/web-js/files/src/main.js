import "./style.css";
import { greet } from "./{{ident}}.js";

const app = document.querySelector("#app");
if (app) {
    app.textContent = greet("{{name}}");
}
