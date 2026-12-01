import csv
import hashlib
import json
import random
import shutil
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = {
    "order_id": "BIGINT", "order_date": "DATE", "month": "VARCHAR",
    "region": "VARCHAR", "channel": "VARCHAR", "amount_cents": "BIGINT",
}
START = date(2025, 1, 1)
END = date(2026, 1, 1)
REGIONS = ("north", "south", "west")
CHANNELS = ("web", "store", "partner")
ARTIFACTS = ("sales.csv", "sales.duckdb", "catalog.json")
TINY = (
    ("2025-01-01", "north", "web", 1000),
    ("2025-01-31", "north", "web", 1001),
    ("2025-02-01", "north", "store", 3000),
    ("2025-03-03", "south", "store", 2999),
    ("2025-03-31", "west", "partner", 4900),
    ("2025-04-05", "south", "web", 0),
    ("2025-06-14", "west", "web", 7500),
    ("2025-12-31", "north", "partner", 1600),
)


def file_hash(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def generate_rows(seed: int, rows: int, tiny: bool):
    rng = random.Random(seed)
    for order_id in range(1, rows + 1):
        if tiny:
            day, region, channel, cents = TINY[order_id - 1]
        else:
            day = (START + timedelta(days=rng.randrange((END - START).days))).isoformat()
            region = rng.choice(REGIONS)
            channel = rng.choice(CHANNELS if region != "south" else CHANNELS[:2])
            cents = rng.randrange(500, 25_001) + 700 * CHANNELS.index(channel)
        yield order_id, day, day[:7], region, channel, cents


@dataclass(frozen=True)
class Fixture:
    path: Path
    manifest: dict
    catalog: dict

    @classmethod
    def load(cls, path: Path) -> "Fixture":
        path = path.resolve()
        manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
        if set(manifest["sha256"]) != set(ARTIFACTS):
            raise ValueError("Fixture manifest must identify all three input artifacts")
        for name in ARTIFACTS:
            if file_hash(path / name) != manifest["sha256"][name]:
                raise ValueError(f"Fixture hash mismatch for {name}")
        catalog = json.loads((path / "catalog.json").read_text(encoding="utf-8"))
        if catalog["version"] != "sales-v1" or catalog["version"] != manifest["catalog_version"]:
            raise ValueError("Unsupported catalog version")
        return cls(path, manifest, catalog)


def create_fixture(output: Path, seed: int, rows: int, tiny: bool = False) -> Fixture:
    if not 0 <= seed < 2**32 or not 1 <= rows <= 100_000:
        raise ValueError("Use a seed from 0 to 4294967295 and 1 to 100000 rows")
    config = {"schema_version": 1, "seed": seed, "row_count": len(TINY) if tiny else rows, "tiny": tiny}
    catalog_source = ROOT / "data" / "metric_catalog.json"
    if output.exists():
        existing = Fixture.load(output)
        if existing.manifest["config"] != config or file_hash(catalog_source) != existing.manifest["sha256"]["catalog.json"]:
            raise ValueError("Fixture exists with different inputs. Choose a new output directory.")
        return existing

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".fixture-", dir=output.parent) as temp:
        stage = Path(temp) / "fixture"
        stage.mkdir()
        csv_path = stage / "sales.csv"
        with csv_path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(SCHEMA)
            writer.writerows(generate_rows(seed, config["row_count"], tiny))
        shutil.copyfile(catalog_source, stage / "catalog.json")
        columns = ", ".join(f"{name} {kind} NOT NULL" for name, kind in SCHEMA.items())
        with duckdb.connect(str(stage / "sales.duckdb"), config={"threads": "1", "memory_limit": "128MB"}) as db:
            db.execute(f"CREATE TABLE sales ({columns}, PRIMARY KEY (order_id))")
            db.execute("INSERT INTO sales SELECT * FROM read_csv(?, header=true, auto_detect=false, columns=?)",
                       [str(csv_path), SCHEMA])
            db.execute("CHECKPOINT")
        hashes = {name: file_hash(stage / name) for name in ARTIFACTS}
        write_json(stage / "manifest.json", {
            "fixture_id": "sha256:" + hashes["sales.csv"],
            "config": config,
            "schema": SCHEMA,
            "time_window": {"start": START.isoformat(), "end_exclusive": END.isoformat()},
            "catalog_version": "sales-v1",
            "provenance": "Synthetic completed orders generated locally. No external data or personal information.",
            "sha256": hashes,
        })
        try:
            stage.rename(output)
        except OSError:
            if not output.is_dir():
                raise
            return create_fixture(output, seed, rows, tiny)
    return Fixture.load(output)
