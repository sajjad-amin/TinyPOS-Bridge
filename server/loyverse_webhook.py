
import os
import hmac
import uuid
import httpx

from fastapi import APIRouter, Request, HTTPException, BackgroundTasks

import printer_ble
import server.db as db
from server.services.print_service import execute_print_job

loyverse_router = APIRouter(prefix="/api/loyverse", tags=["Loyverse"])


def get_receipt_numbers(payload):
    receipts = payload.get("receipts", [])
    if isinstance(receipts, dict):
        receipts = [receipts]

    if not receipts and payload.get("receipt_number"):
        receipts = [payload]

    return [
        str(receipt["receipt_number"])
        for receipt in receipts
        if isinstance(receipt, dict) and receipt.get("receipt_number")
    ]


async def fetch_receipt(number):
    token = os.getenv("LOYVERSE_ACCESS_TOKEN", "").strip()
    if not token:
        raise HTTPException(503, "Loyverse token is missing")

    async with httpx.AsyncClient(timeout=20) as client:
        response = await client.get(
            f"https://api.loyverse.com/v1.0/receipts/{number}",
            headers={"Authorization": f"Bearer {token}"},
        )

    if response.status_code != 200:
        raise HTTPException(502, "Could not fetch receipt from Loyverse")

    return response.json()


def format_receipt(receipt):
    lines = [
        "مجمع القدس",
        "فاتورة بيع",
        "--------------------------",
        f"رقم الفاتورة: {receipt.get('receipt_number', '-')}",
        "--------------------------",
    ]

    for item in receipt.get("line_items", []):
        name = item.get("item_name") or item.get("name") or "مادة"
        qty = item.get("quantity", 1)
        price = item.get(
            "line_total",
            item.get("total_money", item.get("price", 0))
        )
        lines.append(f"{name} x{qty}  {price}")

    lines.extend([
        "--------------------------",
        f"المجموع: {receipt.get('total_money', 0)}",
        f"الخصم: {receipt.get('total_discount', 0)}",
        "",
        "شكراً لزيارتكم",
        "مجمع القدس",
    ])

    return "\n".join(lines)


def already_printed(number):
    with db.get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS loyverse_printed (
                receipt_number TEXT PRIMARY KEY
            )
        """)
        cursor = conn.execute(
            "INSERT OR IGNORE INTO loyverse_printed VALUES (?)",
            (number,),
        )
        conn.commit()
        return cursor.rowcount == 0


@loyverse_router.post("/webhook/{secret}")
async def loyverse_webhook(
    secret: str,
    request: Request,
    background_tasks: BackgroundTasks,
):
    expected = os.getenv("LOYVERSE_WEBHOOK_SECRET", "").strip()

    if not expected or not hmac.compare_digest(secret, expected):
        raise HTTPException(403, "Invalid webhook secret")

    payload = await request.json()

    if payload.get("type") != "receipts.update":
        return {"ok": True, "ignored": True}

    numbers = get_receipt_numbers(payload)
    queued = []

    for number in numbers:
        if already_printed(number):
            continue

        try:
            receipt = await fetch_receipt(number)

            if receipt.get("cancelled_at"):
                continue

            text = format_receipt(receipt)

            bitmap = printer_ble.render_text_to_bitmap(
                text,
                font_size=22,
                strength=4,
            )

            job_id = str(uuid.uuid4())

            db.insert_job(
                job_id=job_id,
                job_type="text",
                status="printing",
                api_key="web_ui",
                image=bitmap,
                strength=4,
                scale=1.0,
                autocrop=True,
                keep_job=False,
            )

            background_tasks.add_task(execute_print_job, job_id)
            queued.append(number)

        except Exception:
            with db.get_connection() as conn:
                conn.execute(
                    "DELETE FROM loyverse_printed WHERE receipt_number = ?",
                    (number,),
                )
                conn.commit()
            raise

    return {"ok": True, "queued": queued}
