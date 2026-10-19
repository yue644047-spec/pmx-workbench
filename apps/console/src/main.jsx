import React from "react";
import { createRoot } from "react-dom/client";
import "@carbon/styles/css/styles.css";
import App from "./App.jsx";
import "./styles.css";
import { installFetchAuth } from "./auth.js";

installFetchAuth();

createRoot(document.getElementById("root")).render(<App />);
