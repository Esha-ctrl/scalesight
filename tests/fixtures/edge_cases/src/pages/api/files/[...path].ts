import { withAuth } from "../../../lib/auth";
import { db } from "../../../lib/db";

async function handler(req: any, res: any) {
  if (req.method !== "GET") return res.status(405).end();
  const account = await db.account.findFirst({ where: { slug: req.query.path[0] } });
  return res.json(account);
}

export default withAuth(handler);
