import argparse
import asyncio

import pandas as pd

from app.core.config import settings
from app.services.pricing.analysis import analyze
from app.services.zzap.client import ZzapClient


async def run(args):
    df = pd.read_excel(args.input) if args.input.endswith("xlsx") else pd.read_csv(args.input)
    if args.limit:
        df = df.head(args.limit)
    client = ZzapClient()
    rows = []
    try:
        for _, r in df.iterrows():
            art, brand = str(r.iloc[args.col_art]), str(r.iloc[args.col_brand])
            own = float(r.iloc[args.col_price])
            try:
                st = analyze(await client.search(art, brand), settings.excluded)
                status = "ok" if st.n_offers else "no_offers"
            except Exception as e:
                st, status = None, f"error: {e}"
            rows.append({
                "art": art, "brand": brand, "price_own": own, "status": status,
                **(vars(st) if st else {}),
            })
            print(rows[-1])
    finally:
        await client.aclose()
    pd.DataFrame(rows).to_excel(args.output, index=False)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("input")
    p.add_argument("--output", default="data/result.xlsx")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--col-art", type=int, default=0)
    p.add_argument("--col-brand", type=int, default=1)
    p.add_argument("--col-price", type=int, default=3)
    asyncio.run(run(p.parse_args()))


if __name__ == "__main__":
    main()
