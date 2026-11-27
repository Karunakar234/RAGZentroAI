# 📊 Data Analysis Agent

Upload a CSV or Excel file and ask questions in plain English. A sample `sample_sales.csv` is included.

```bash
pip install -r requirements.txt
streamlit run app.py
```
Try:
- *Which region had the highest total revenue?*
- *Who are the top 3 sales reps by revenue?*
- *Is there a correlation between discount_pct and units?*
- *Show me all Laptop sales over 20,000.*

## How it works
- `make_tools(df)` creates **7 safe tools** bound to your DataFrame: `describe_data`, `show_rows`, `value_counts`, `group_aggregate`, `filter_rows`, `top_n`, `correlation`.
- The model **chooses** the tools and arguments. **pandas** does the math, so the numbers are exact rather than "LLM arithmetic".
- `ask()` returns the updated message history, so follow-up questions ("and for the West only?") keep their context.

### Why not let the LLM write pandas code?
Many demos do `exec(llm_output)`. That's convenient, but it lets the model run *anything* on your machine, and small local models often write broken code. Fixed tools are safer and more reliable. A sandbox is the proper way to allow free-form code; see the ROADMAP.

## Try it yourself
- Add a `monthly_trend(date_column, value_column)` tool (`df.resample`).
- Add a chart: have a tool return JSON, then render it with `st.bar_chart`.
- Point it at an export of your own data, such as bank transactions or a job-application tracker.
