import type { NextApiRequest, NextApiResponse } from "next";
import { prisma } from "../../../lib/prisma";

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  if (req.method === "GET") {
    // Planted problem: unbounded list, no take/skip.
    const products = await prisma.product.findMany({
      orderBy: { createdAt: "desc" },
    });
    return res.status(200).json(products);
  }

  if (req.method === "POST") {
    const { name, description, priceCents, category } = req.body;
    const product = await prisma.product.create({
      data: { name, description, priceCents, category },
    });
    return res.status(201).json(product);
  }

  res.setHeader("Allow", "GET, POST");
  return res.status(405).end();
}
