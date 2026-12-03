"""Generate a standalone resume tailored to one job description."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agent.resume_tailoring import tailor_resume
from agent.settings import load_settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jd", required=True, help="Text file containing the full job description")
    parser.add_argument("--resume", required=True, help="Current PDF, DOCX, TXT or TEX resume")
    parser.add_argument("--output", default="tailored-resume.pdf", help="Output PDF path")
    parser.add_argument("--title", default="Target role")
    parser.add_argument("--company", default="Target company")
    parser.add_argument("--career-evidence", help="Optional file of additional verified career facts")
    parser.add_argument("--latex", action="store_true",
                        help="Use the legacy LaTeX generation/compiler path instead of normal PDF output")
    args = parser.parse_args()
    load_settings()
    jd = Path(args.jd).read_text(encoding="utf-8")
    evidence = Path(args.career_evidence).read_text(encoding="utf-8") if args.career_evidence else ""
    result = tailor_resume(jd, args.resume, output_path=args.output, title=args.title,
                           company=args.company, career_evidence=evidence, latex=args.latex)
    print(f"PDF: {Path(args.output).resolve()}")
    print(f"Measured JD requirement coverage: {result['match_percent']}%")
    if result["match_percent"] < 90:
        print("Coverage is below 90%; unsupported requirements were not fabricated.")
        if result["missing_requirements"]:
            print("Not shown: " + ", ".join(result["missing_requirements"]))


if __name__ == "__main__":
    main()
