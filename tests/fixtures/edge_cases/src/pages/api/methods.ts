import { db } from "../../lib/db";

export default async function handler(req: any, res: any) {
  const total = await db.invoice.count();
  switch (req.method) {
    case "GET":
    case "HEAD":
      return res.json({ total, rows: await db.invoice.findMany({ take: 10 }) });
    case "PUT":
      return res.json(await db.invoice.updateMany({ data: { paid: true } }));
    default:
      return res.status(405).end();
  }
}
