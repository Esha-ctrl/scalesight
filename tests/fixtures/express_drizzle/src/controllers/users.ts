import { eq } from "drizzle-orm";
import { db } from "../db";
import { posts, users } from "../db/schema";

export const list = async (_req: any, res: any) => {
  res.json(await db.select().from(users));
};

export async function show(req: any, res: any) {
  res.json(await db.query.users.findFirst({ where: eq(users.id, Number(req.params.id)) }));
}

export async function postsOf(req: any, res: any) {
  const rows = await db
    .select()
    .from(posts)
    .where(eq(posts.authorId, Number(req.params.id)))
    .orderBy(posts.createdAt);
  res.json(rows);
}

export async function createPost(req: any, res: any) {
  const [post] = await db.insert(posts).values({ ...req.body, authorId: Number(req.params.id) }).returning();
  res.status(201).json(post);
}
