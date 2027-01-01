"""CLI for the specification's documented script-to-plan format."""
import argparse
import json
from pathlib import Path
from studio.plan import ScriptError, compile_plan, parse


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description='Compile an Africa A to Z UTF-8 script into a rough shot plan.')
    parser.add_argument('script',type=Path)
    args=parser.parse_args()
    try:
        print(json.dumps(compile_plan(parse(args.script.read_text(encoding='utf-8'))),ensure_ascii=False,indent=2))
    except (ScriptError,OSError) as exc:
        parser.exit(1,str(exc)+'\n')
