"""Entry point for `python -m src.ai_agent` and `python -m src.ai_agent.decision_cli`.

Delegates to the decision_cli module's main function.
"""

from src.ai_agent.decision_cli import main

if __name__ == "__main__":
    main()
