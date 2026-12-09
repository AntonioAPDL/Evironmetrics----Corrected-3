"""Route public refresh commands through an explicit current scientific authority."""
from pathlib import Path
import json
import subprocess
import sys


def refresh_active_authority(article_root: Path, *, check=False) -> bool:
    root = Path(article_root).resolve()
    if not (root / "config/publication_authority.json").is_file():
        return False
    active = json.loads((root / "config/publication_authority.json").read_text())
    if active.get("kind") == "gaussian_correctness_refit":
        verifier = "promote_gaussian_refits.py"
    elif active.get("kind") == "emos_nwm_multimodel_extension":
        verifier = "promote_emos_comparisons.py"
    else:
        raise ValueError("Unknown current scientific authority")
    commands = [
        [sys.executable, "-B", str(root / "scripts" / verifier), "--article-root", str(root), "--check-sources"],
        [sys.executable, "-B", str(root / "scripts/compact_publication.py"), "--root", str(root)] + (["--check"] if check else []),
        [sys.executable, "-B", str(root / "scripts/predictive_synthesis_figures.py"), "--root", str(root), "--check"],
        [sys.executable, "-B", str(root / "scripts/publication_package.py"), "--article-root", str(root), "--check"],
    ]
    for command in commands:
        subprocess.run(command, cwd=root, check=True)
    print("Refreshed active publication tables and verified current figure and source lineage. Historical result bundles are preserved.")
    return True
