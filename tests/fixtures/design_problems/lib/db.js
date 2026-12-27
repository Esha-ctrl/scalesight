const { Pool } = require("pg");

const pool = new Pool();
let reportPool;

function getReportPool() {
  if (!reportPool) reportPool = new Pool();
  return reportPool;
}

module.exports = { pool, getReportPool };
