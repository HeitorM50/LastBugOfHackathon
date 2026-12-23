# SkillGap

SkillGap compares what an agent skill promises with what its files actually do, and shows the exact line where the two don't match.

Built for ForgeHacks, AI + Cybersecurity track. Work in progress.

## Structure

- `backend/`: FastAPI service that fetches a skill, extracts its actions and decides the verdict
- `frontend/`: React + Vite interface
- `eval/`: harmless test skills, expected labels and the evaluation script

No file from an analyzed skill is ever executed.
