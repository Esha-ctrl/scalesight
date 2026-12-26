import { db } from "../../lib/db";

async function loadAccount(slug: string) {
  return db.account.findFirst({ where: { slug } });
}

export default async function handler(_req: any, res: any) {
  const invoices = await db.invoice.findMany({ take: 20 });
  for (const invoice of await db.invoice.findMany({ where: { paid: true }, take: 5 })) {
    res.write(String(invoice.id));
  }
  const accounts = await Promise.all(invoices.map((invoice) => loadAccount(invoice.accountSlug)));
  res.json(accounts);
}
