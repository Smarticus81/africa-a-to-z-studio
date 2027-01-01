"""One foreground supervisor for the API and its separate local render worker."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import uvicorn


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=int(os.getenv('PORT',3000)))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    os.chdir(root)
    if not (root / 'dist/index.html').exists():
        subprocess.run(['npm','run','build'],check=True)
    worker = subprocess.Popen([sys.executable,'-m','studio.worker'])
    production = subprocess.Popen([sys.executable,'-m','studio.production.render'])
    try:
        uvicorn.run('studio.api:create_app',factory=True,host=args.host,port=args.port)
    finally:
        for process in (production, worker):
            process.terminate()
        for process in (production, worker):
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == '__main__':
    main()
