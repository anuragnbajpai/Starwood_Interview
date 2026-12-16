# Strands order and returns assistant

Four Python Strands agents handle customer conversations:

```text
customer message + conversation history
                |
         query_rewriter       -> validated standalone query
                |
          orchestrator        -> validated specialist selection
           /          \
    query_agent    return_agent
    orders/items   numbered recent purchases -> item selection -> eligibility -> refund quote
                                     |
                         customer confirms the displayed quote
                                     |
                               submit_return
                                     |
                          data/return_request.json
```

The application dispatches the orchestrator's validated route. The application processes an
explicit confirmation of a displayed quote directly, so submitting does not require another
model call. Agent messages cannot authorize a return. Each `SupportApplication` has a separate
customer identity, conversation history, and pending quote.
Every new return starts with a numbered list of the items in the customer's 10 most recent
orders, sorted newest first. Each item has its own number, including items in the same order.
The list shows item names, order IDs, purchase dates, purchased quantities, and order status.
The customer replies with a number such as `2` or `item 2`. The application keeps the displayed
number-to-item mapping in the session and binds subsequent return tools to that selection.
The list includes purchases regardless of return eligibility; eligibility is checked after
selection. Type `/items` to choose another item. An invalid number repeats the list.

## Run

Requires Python 3.10+. This workspace's ignored `.env` is configured to use Google's Gemini
API for all four Strands agents. Install dependencies and start the assistant in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py --email alice.chen@example.com --trace
```

For a new checkout, create a project `.env` using `.env.example` and provide `GEMINI_API_KEY`.
This workspace already has its key configured. The file is ignored by Git and is loaded from
the project directory regardless of the current working directory. Existing environment
variables take precedence. The provider also accepts `GOOGLE_API_KEY`.

```dotenv
STRANDS_PROVIDER=gemini
GEMINI_API_KEY=your-gemini-api-key
```

The Gemini default is `gemini-3.8-flash`; `--model-id` or `STRANDS_MODEL_ID` overrides it.
The application runs on this machine and sends LLM prompts and retrieved order data to
Google's Gemini API. The JSON tools continue to operate on the selected local data directory.
API keys are excluded from model configuration reports and redacted from displayed errors.

To use local inference instead, start [Ollama](https://ollama.com/download/windows) and select
the local provider explicitly:

```powershell
ollama serve
# In another terminal:
python main.py --provider ollama --model-id gemma4:e2b --email alice.chen@example.com --trace
```

`gemma4:e2b` is installed on this machine. For another machine, download it with
`ollama pull gemma4:e2b`. `--ollama-host`/`OLLAMA_HOST` defaults to `http://127.0.0.1:11434`.
The local startup check reports unavailable servers, missing models, and unsupported tools.

Bedrock remains available only when explicitly selected:

```powershell
python main.py --provider bedrock --email alice.chen@example.com --model-id YOUR_BEDROCK_MODEL_ID
```

Only the Bedrock option requires AWS credentials and model access. Set `AWS_PROFILE` to a
configured profile if using that option. `STRANDS_PROVIDER` selects the project provider;
without configuration the fallback is `ollama`. You can inject any Strands model through
`SupportApplication(model_factory=...)`.

The supplied orders are dated in 2026. For repeatable demonstrations:

```powershell
python main.py --email alice.chen@example.com --as-of 2026-12-14 --trace
```

Example conversation:

```text
You: Show my orders.
You: I want to return an item.
Assistant: Here are the items from your most recent orders (newest first):
1. Wireless Charging Pad | Order ORD-1011 | Purchased 2026-12-09 | Quantity 2 | Status: delivered
2. Laptop Sleeve 14-inch | Order ORD-1012 | Purchased 2026-10-05 | Quantity 1 | Status: delivered
Which item would you like to return? Enter its item number from this list.
You: 1
Assistant: ... asks for item condition, packaging, and how many units to return ...
You: Return one. It is opened and I have the original packaging.
Assistant: ... Estimated refund: $34.00 USD. ... Reply 'yes' or '/confirm' ...
You: yes
Assistant: Return request RET-... submitted ... Estimated refund: $34.00 USD.
```

After selecting an item number, the assistant asks for missing condition, packaging, or quantity.
`no`/`/cancel` cancels item selection or a pending quote. `/cancel` also cancels an ongoing return.
A different
message also invalidates that quote; a fresh quote must be displayed before confirmation.
History and quotes live in memory for one process; submitted requests persist across restarts.

## Custom tools and data

| Tool | Inputs and behavior |
| --- | --- |
| `get_orders` | `user_email`; lists only that customer's orders. |
| `get_item` | `user_email`, optional `order_id`, partial `item_name`, exact `item_id`; returns all matches and flags ambiguity. |
| `check_return_eligiblity` | `user_email`, `order_id`, `item_id`, optional `item_condition`, `has_original_packaging`, `quantity`; returns eligibility, reasons, missing fields, and policy. Spelling matches the requested name. |
| `calculate_refund_amount` | Same selection plus condition, optional packaging, quantity, and reason; creates a session-owned quote including fees and the net refund. |
| `submit_return` | `user_email`, `quote_id`, `user_agreed`; rechecks eligibility and quote terms, and appends a request only with application-recorded customer consent. |

Source data is `data/order.json` and `data/product_return_policy.json`. `orders.json` is used
only when `order.json` is absent. `--data-dir` selects another directory with these filenames.
The order's purchase price is authoritative; catalog `unit_price` is not used for refunds.
No orders or policy files are modified. Invalid or missing required data blocks the operation.

Policy interpretation:

- Return windows start on delivery and include the last day. Normal operation uses today's
  date in America/New_York; `--as-of` is a deliberate demo override, never an agent tool input.
- Only delivered items are eligible. Refunded, cancelled, and shipping orders are rejected.
- A zero-day window is final sale. The supplied policy's defective-item exception allows a
  defective final-sale return; it specifies no separate defect deadline. Positive windows
  still apply to defective items. Original packaging is required whenever the policy says so,
  including defective items because the JSON does not grant a packaging exception.
- Opened/unopened refunds use the policy percentage. Zero-percent refunds are ineligible.
  Qualifying defective returns receive the full purchase price without return shipping fees.
- Refund = purchase price × return quantity × refund percentage − return shipping fee,
  floored at zero. Shipping is charged once per submitted item request. USD and excluding tax
  and original outbound shipping are assumptions because the source data contains neither.
  Monetary results use decimal arithmetic rounded to cents.
- Submitted requests reserve their quantities; cancelled/rejected requests do not. A retry of
  the same quote returns its existing request. Writes use a process-safe file lock and atomic
  replacement to prevent lost updates and partially written JSON.

The CLI email selects a customer for this local demo. A deployed application must obtain that
email from authenticated session identity. Tools enforce that the email cannot change within
the session. Returns are recorded locally; this demo does not contact a payment processor.

## Validation

```powershell
python -m unittest discover -s tests -v
```

Tests use temporary copies of the data and do not invoke a model server or modify the sample requests.
They cover lookup, ownership, eligibility, refunds, confirmation, duplicate/partial returns,
concurrent writes, corrupted data, and the conversation pipeline.

The [R6 golden eval suite](evals/README.md) adds 15 versioned cases covering happy paths,
exact sets/refunds, ambiguity, missing or stale data, write proposals, rejection, and malicious
instructions embedded in data. It uses frozen fixtures, explicit expected outcomes, state
snapshots, and per-category reports:

```powershell
python -m evals.run --mode contract
python -m evals.run --mode live
```

Contract mode checks deterministic behavior without inference. Live mode evaluates the actual
Strands agents and configured model, including routing, grounded answers, and injection resistance.
Both modes isolate writes from production data. See the eval guide for case selection and reports.

Strands API references: [structured output](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/agents/structured-output/),
[local Ollama models](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/model-providers/ollama/),
and [Bedrock configuration](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/model-providers/amazon-bedrock/).
