import type { NextApiRequest, NextApiResponse } from "next";
import { prisma } from "../../../lib/prisma";

export default async function handler(req: NextApiRequest, res: NextApiResponse) {
  switch (req.method) {
    case "GET": {
      const product = await prisma.product.findUnique({
        where: { id: Number(req.query.id) },
      });
      return product ? res.status(200).json(product) : res.status(404).end();
    }
    case "DELETE":
      await prisma.product.delete({ where: { id: Number(req.query.id) } });
      return res.status(204).end();
    default:
      res.setHeader("Allow", "GET, DELETE");
      return res.status(405).end();
  }
}
