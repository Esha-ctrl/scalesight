import { PrismaClient } from "@prisma/client";

export const db = new PrismaClient();

export async function listInvoices() {
  return db.invoice.findMany({ where: { paid: false } });
}
