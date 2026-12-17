import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";

// адрес вида /doc/ открывает раздел документов внутри приложения
if (/^\/doc\/?$/.test(location.pathname)) history.replaceState(null, "", "/#/doc");

createRoot(document.getElementById("root")!).render(<StrictMode><App /></StrictMode>);
