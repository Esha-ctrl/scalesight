const express = require("express");
const axios = require("axios");
const pRetry = require("p-retry");
const { Client } = require("pg");
const { pool, getReportPool } = require("../lib/db");
const { reply } = require("../lib/ai");

const router = express.Router();
const cache = new Map();

// Paid call, no timeout, no rate limit (the SDK retries by itself).
router.post("/api/chat", async (req, res) => {
  res.json({ reply: await reply(req.body.message) });
});

// Outside call with no timeout, no retry and no fallback.
router.get("/api/weather", async (req, res) => {
  const response = await fetch("https://weather.example.com/today");
  res.json(await response.json());
});

// Timeout and a fallback: nothing to flag.
router.get("/api/rates", async (req, res) => {
  try {
    const { data } = await axios.get("https://rates.example.com/latest", { timeout: 2000 });
    res.json(data);
  } catch {
    res.json({ rates: null });
  }
});

// Retried by p-retry, with an abort signal: nothing to flag.
router.get("/api/status", async (req, res) => {
  const response = await pRetry(() =>
    fetch("https://status.example.com", { signal: AbortSignal.timeout(2000) }),
  );
  res.json(await response.json());
});

// A new connection for every request; whole rows; the same read for everyone, not cached.
router.get("/api/report", async (req, res) => {
  const client = new Client();
  await client.connect();
  const { rows } = await client.query("SELECT * FROM orders");
  await client.end();
  res.json(rows);
});

// The pool is made once and reused; named columns; cached.
router.get("/api/summary", async (req, res) => {
  if (cache.has("summary")) return res.json(cache.get("summary"));
  const { rows } = await getReportPool().query("SELECT id, total_cents FROM orders");
  cache.set("summary", rows);
  res.json(rows);
});

// Same read for everyone, but cached by the browser and CDN.
router.get("/api/latest", async (req, res) => {
  const { rows } = await pool.query("SELECT id, total_cents FROM orders ORDER BY created_at DESC LIMIT 10");
  res.set("Cache-Control", "public, max-age=60");
  res.json(rows);
});

module.exports = router;
