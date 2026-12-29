// ESP Mobile: номер по фото (POST, тело - изображение) и заказ-наряд по введённому номеру (GET ?plate=).
import { NextRequest, NextResponse } from "next/server";

import { lookupWorkOrderByPlate, recognizePlatePhoto } from "@/lib/mobile-api";

export const dynamic = "force-dynamic";

function failure(err: unknown) {
  const message = err instanceof Error ? err.message : "Unknown error";
  return NextResponse.json({ error: message }, { status: 502 });
}

export async function GET(request: NextRequest) {
  const plate = request.nextUrl.searchParams.get("plate")?.trim();
  if (!plate) return NextResponse.json({ error: "Укажите номер" }, { status: 400 });
  try {
    return NextResponse.json(await lookupWorkOrderByPlate(plate));
  } catch (err) {
    return failure(err);
  }
}

export async function POST(request: NextRequest) {
  try {
    const image = await request.arrayBuffer();
    if (image.byteLength === 0) return NextResponse.json({ error: "Пустое фото" }, { status: 400 });
    const tight = request.nextUrl.searchParams.get("tight") === "1";
    return NextResponse.json(
      await recognizePlatePhoto(image, request.headers.get("content-type") ?? "image/jpeg", tight),
    );
  } catch (err) {
    return failure(err);
  }
}
