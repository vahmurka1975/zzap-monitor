import argparse
import asyncio
import os

import pandas as pd

from app.core.config import settings
from app.services.pricing.analysis import analyze
from app.services.zzap.client import ZzapClient


def load_price(path: str) -> pd.DataFrame:
    # В прайсе нет строки заголовков, поэтому header=None; всё читаем как текст
    if path.lower().endswith((".xlsx", ".xls")):
        df = pd.read_excel(path, header=None, dtype=str)
    else:
        try:
            df = pd.read_csv(path, header=None, dtype=str, sep=None,
                             engine="python", encoding="utf-8-sig")
        except UnicodeDecodeError:
            df = pd.read_csv(path, header=None, dtype=str, sep=None,
                             engine="python", encoding="cp1251")
    return df.dropna(how="all")


def to_float(value) -> float:
    s = str(value).replace("\u00a0", "").replace(" ", "").replace(",", ".")
    return float(s)


def clean_art(value) -> str:
    s = str(value).strip()
    return s[:-2] if s.endswith(".0") else s


async def run(args):
    max_days = args.max_days if args.max_days is not None else settings.max_days
    df = load_price(args.input)
    if args.limit:
        df = df.head(args.limit)
    client = ZzapClient()
    rows = []
    try:
        for _, r in df.iterrows():
            art = clean_art(r.iloc[args.col_art])
            brand = str(r.iloc[args.col_brand]).strip()
            try:
                own = to_float(r.iloc[args.col_price])
            except ValueError:
                rows.append({"art": art, "brand": brand, "price_own": None,
                             "status": "error: некорректная цена"})
                print(rows[-1])
                continue
            try:
                st = analyze(await client.search(art, brand), settings.excluded, max_days)
                status = "ok" if st.n_offers else "no_offers"
            except Exception as e:
                st, status = None, f"error: {e}"
            rows.append({
                "art": art, "brand": brand, "price_own": own, "status": status,
                **(vars(st) if st else {}),
            })
            print(rows[-1])
    except KeyboardInterrupt:
        print("Прервано, сохраняю то, что успело обработаться")
    finally:
        await client.aclose()
        out_dir = os.path.dirname(args.output)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        pd.DataFrame(rows).to_excel(args.output, index=False)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input")
    p.add_argument("--output", default="data/result.xlsx")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--col-art", type=int, default=0)
    p.add_argument("--col-brand", type=int, default=1)
    p.add_argument("--col-price", type=int, default=4)
    p.add_argument("--max-days", type=int, default=None)
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()