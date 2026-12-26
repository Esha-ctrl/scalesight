import express from "express";
import axios from "axios";
import api from "./routes";

const app = express();
const cache = new Map<string, string>();

app.use(express.json());
app.use("/api/v1", api);
app.get("/healthz", (_req, res) => res.send("ok"));

// Not routes: an HTTP client and a Map share method names with Express.
axios.get("/remote", { timeout: 1000 }).catch(() => {});
cache.get("key");

app.listen(3000);
