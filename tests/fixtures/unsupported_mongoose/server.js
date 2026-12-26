const express = require("express");
const app = express();
app.get("/notes", async (req, res) => res.json([]));
app.listen(3000);
