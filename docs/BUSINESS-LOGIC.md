# AI Personal Finance Assistant – Business Logic

## Idea Overview
I currently use an Excel spreadsheet with multiple sheets to track my personal finances. It contains a lot of rules, constraints, and categories, making financial tracking more complicated than necessary.

The idea is to turn this into an **AI-powered personal finance assistant that works through Telegram**, allowing me to manage my finances simply by chatting with it.

## How It Should Work
The user communicates with the AI assistant using tool calls through natural language in Telegram.

Examples:
- **Income:** "I received my salary today, €800."
- **Additional income:** "I just received my €200 scholarship."
- **Expense:** "I spent €9 on a mouse today."
- **Financial questions:** "How much have I spent this month?"

The assistant automatically records transactions, recognizes dates, categorizes expenses, and keeps track of the user's finances.

## Core Features

1. **Income Tracking** – Record salaries, scholarships, and any additional income through chat.
2. **Expense Tracking** – Record expenses naturally without manually filling out forms.
3. **Simple Spending Categories** – Automatically organize expenses into three broad categories:
   - **Fixed & Bills:** Rent, master's tuition, electricity and water, phone and internet.
   - **Essentials & Living:** Groceries, student cafeteria, hygiene, haircuts, trips home, public transport and taxis.
   - **Lifestyle & Misc:** Going out, eating out, clothing, and miscellaneous purchases.
4. **Monthly Reports** – On the 1st of every month, automatically send a short summary of income, expenses, spending by category, and savings.
5. **Weekly Reports** – Every Sunday at 6 PM, send a summary of how much was spent during the week and where the money went.
6. **Daily Expense Reminders** – If no expenses have been recorded that day, automatically send a Telegram message at 9 PM: "Hey, did you spend any money today?"
7. **Financial Q&A** – Allow users to ask questions about their finances, spending habits, and available money.

## Nice-to-Have Features

- **Grounded Purchase Planning** – Ask "When can I afford a €500 monitor?" and receive an estimate based on actual financial data rather than generic assumptions.
  - Example using November's numbers:
    - Actual net savings pace: €251.11/month → approximately 2 months.
    - Planned budget savings pace: €184.09/month → approximately 2.7 months.
  - Optionally suggest how reducing Lifestyle & Misc spending could help reach the goal sooner.
- **Spending Insights** – Identify spending patterns, compare previous weeks or months, and highlight unusual expenses.
- **Savings Goals** – Track progress toward planned purchases or savings targets.

## Key Principle
The experience should feel like **talking to a personal financial assistant, not filling out a spreadsheet**.

The goal is to minimize rules, constraints, manual categorization, and unnecessary interactions while making financial tracking simple, useful, proactive, and conversational.