import express from "express";
import { db } from "../db";
import { posts } from "../db/schema";

export const postsRouter = express.Router();

postsRouter.get("/", async (_req, res) => {
  res.json(await db.select().from(posts).limit(20));
});

postsRouter.get("/:slug", async (req, res) => {
  res.json(await db.query.posts.findFirst({ with: { author: true } }));
});
