import json
import logging
from time import sleep

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from src.business.model import calculate
from src.checklists import materialize_run_checklist
from src.datasets import read_dataset
from src.queue import wait_for_work
from src.runs import claim_run, finish_run
from src.settings import HEARTBEAT
from src.storage import engine

LOG = logging.getLogger(__name__)


def evaluate(rows, options):
    result = calculate(rows, options)
    items = result["items"]
    case_ids = {row["case_id"] for row in rows}
    item_ids = {item["case_id"] for item in items}
    if not items or len(items) != len(item_ids) or not item_ids <= case_ids:
        raise ValueError("Calculation produced missing, duplicate, or unknown case IDs")
    if not isinstance(result["metrics"], dict) or any(
        not isinstance(item["action"], str) or not item["action"].strip() for item in items
    ):
        raise ValueError("Calculation produced invalid metrics or disposition")
    json.dumps(result, allow_nan=False)
    return result


def process_once():
    with engine.begin() as conn:
        job = claim_run(conn)
        rows = read_dataset(conn, job["dataset_id"]) if job else None
    if job is None:
        return False
    result = None
    error_message = None
    try:
        result = evaluate(rows, job["options"])
    except ValueError as error:
        error_message = str(error)[:1000]
    except Exception:
        LOG.exception("Unexpected failure while calculating %s", job["id"])
        error_message = "Unexpected calculation error; see worker logs"
    with engine.begin() as conn:
        finish_run(conn, job, "succeeded" if result is not None else "failed",
                   result=result, error=error_message)
    if result is not None:
        # 成功后把每台一行的清单幂等落到当天表；失败不回滚已提交的 run 结果。
        try:
            with engine.begin() as conn:
                day, row_count = materialize_run_checklist(conn, job, result)
            LOG.info("checklist materialized day=%s rows=%s run=%s",
                     day.isoformat(), row_count, job["id"])
        except Exception:
            LOG.exception("Checklist materialization failed for run %s", job["id"])
    return True


def main():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            busy = process_once()
            HEARTBEAT.touch()
            if not busy:
                wait_for_work()
        except (RedisError, SQLAlchemyError):
            LOG.exception("Worker dependency unavailable")
            sleep(2)


if __name__ == "__main__":
    main()
