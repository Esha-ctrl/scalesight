import { eq } from "drizzle-orm";
import { db } from "../db";
import { sessions } from "../db/schema";

export async function requireUser(req: any, res: any, next: any) {
  const [session] = await db.select().from(sessions).where(eq(sessions.token, req.headers.authorization));
  if (!session) return res.status(401).end();
  next();
}
