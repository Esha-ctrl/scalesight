import { Router } from "express";
import { postsRouter } from "./posts";
import usersRouter from "./users";

const api = Router();
api.use("/users", usersRouter);
api.use("/posts", postsRouter);

export default api;
