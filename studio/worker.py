"""One durable worker per local project. Safe to restart between jobs."""
import time
from .render import Canceled, render_job
from .store import Store


def run():
    store = Store()
    while True:
        job = store.claim()
        if not job:
            time.sleep(.5)
            continue
        try:
            render_job(store,job)
        except Canceled:
            store.update_job(job['id'],status='canceled',error='Canceled. Completed cached segments can be reused by the next preview.')
        except Exception as exc:
            store.update_job(job['id'],status='failed',error=f'{type(exc).__name__}: {str(exc)[:400]}')


if __name__ == '__main__':
    run()
