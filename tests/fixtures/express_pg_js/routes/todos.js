const express = require("express");
const db = require("../db");
const todos = require("../controllers/todos");

const router = express.Router();

// Planted problem: unbounded list.
router.get("/", async (req, res) => {
  const { rows } = await db.query("SELECT * FROM todos ORDER BY created_at DESC");
  res.json(rows);
});
router.get("/:id", todos.show);
router.get("/user/:userId", todos.byUser);
router.delete("/:id", async (req, res) => {
  await db.query("DELETE FROM todos WHERE id = $1", [req.params.id]);
  res.status(204).end();
});

module.exports = router;
