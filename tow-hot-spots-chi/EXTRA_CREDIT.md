# Extra-credit checklist (fill the last column with proof on Dec 1)
| Item | Pts | Built in repo | You must do / show |
|---|---|---|---|
| Host it live | 25 | `app.py` | Deploy on Streamlit Community Cloud; paste URL |
| Back-end service | 100 | `api.py`, `render.yaml`; app calls it via `API_URL` | Deploy to Render; set `API_URL` secret in Streamlit; show `/health` + `/docs` |
| Live data on a schedule | 100 | `data_pipeline.py`, `refresh_data.yml` | Trigger workflow once; show green run + new timestamp |
| Database | 50 | SQLite, 8 tables + indexes | — |
| Predictive model, multivariate / non-binary | 100 | `train_model.py`: Poisson regressor predicting expected NUMBER of relocations from 10 variables; MAE + deviance vs baseline on held-out days | Show the app's *Model & data* screen |
| Predictive model, binary classifier | 50 | `train_model.py`: classifier for yes/no 'relocation in this cell today'; ROC-AUC, PR-AUC, top-decile lift on held-out days | Same screen |
| Email / SMS | 25 + 25 | `notify.py` (SMTP / Twilio) | Add credentials; send yourselves a test; screenshot |
| RSS feed | 25 | `GET /feed.xml` | Open it in a feed reader; screenshot |
| Discord / Telegram / Slack | 25 each | `notify.py` channel + daily broadcast | Create webhook/bot, set env vars, screenshot the post |
| Real users | 10 each, max 100 | Alerts/feedback form, `PRIVACY.md`, `feedback` table | Recruit people; export `feedback` rows with permission_to_quote=1 |
| Professional GitHub | 50 | README, LICENSE, .gitignore, CI | Add screenshots; replace OWNER + contact email in `PRIVACY.md`/app |
