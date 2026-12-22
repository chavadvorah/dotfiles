"""`dotfiles install prog`: a checklist that installs programs and sets up accounts."""

from .installers import Context
from .items import run_setup

__all__ = ["Context", "run_setup"]
