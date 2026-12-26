import { NextResponse } from "next/server";
import { prisma } from "../../../lib/prisma";

type OrderLine = { productId: number; priceCents: number; quantity: number };

export async function GET() {
  const orders = await prisma.order.findMany({
    orderBy: { createdAt: "desc" },
    take: 50,
  });

  // Planted problem: N+1, one user query per order.
  const result: Array<(typeof orders)[number] & { userName?: string }> = [];
  for (const order of orders) {
    const user = await prisma.user.findUnique({ where: { id: order.userId } });
    result.push({ ...order, userName: user?.name });
  }
  return NextResponse.json(result);
}

export async function POST(request: Request) {
  const { userId, items }: { userId: number; items: OrderLine[] } = await request.json();
  const order = await prisma.order.create({
    data: {
      userId,
      totalCents: items.reduce((sum, item) => sum + item.priceCents * item.quantity, 0),
      items: { create: items.map(({ productId, quantity }) => ({ productId, quantity })) },
    },
  });
  return NextResponse.json(order, { status: 201 });
}
