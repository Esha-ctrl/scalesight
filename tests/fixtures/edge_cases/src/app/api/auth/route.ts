import { db } from "@/lib/db";

const handler = async () => {
  await db.$executeRaw`UPDATE "Account" SET seen = now()`;
  return new Response("ok");
};

export { handler as GET, handler as POST };
