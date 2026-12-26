import { NextResponse } from "next/server";
import { prisma } from "../../../../../lib/prisma";

export const GET = async (_request: Request, { params }: { params: Promise<{ id: string }> }) => {
  const { id } = await params;
  const orders = await prisma.order.findMany({
    where: { userId: Number(id) },
    orderBy: { createdAt: "desc" },
    take: 20,
  });
  return NextResponse.json(orders);
};
