const db = require("../db");

const FIND_TODO = "SELECT * FROM todos WHERE id = $1";

exports.show = async (req, res) => {
  const { rows } = await db.query(FIND_TODO, [req.params.id]);
  res.json(rows[0]);
};

exports.byUser = async (req, res) => {
  const sql = `SELECT * FROM todos WHERE user_id = $1 ORDER BY created_at DESC`;
  const { rows } = await db.query({ text: sql, values: [req.params.userId] });
  res.json(rows);
};
