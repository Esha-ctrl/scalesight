const express = require("express");

const app = express();
app.use(express.json());
app.use("/todos", require("./routes/todos"));
require("./routes/health")(app);

app.listen(3000);
