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

Every message follows the same three steps in `app.py`, including item numbers, confirmations,
and cancellations. The LLM interprets the message, selects the specialist, chooses tools, and
writes the customer-facing response. Python validates structured outputs and saves history.

| LLM responsibilities | Deterministic Python responsibilities |
| --- | --- |
| Rewrite queries, resolve references, and route requests | Validate the route and keep each session bound to its customer email |
| Show a numbered list, interpret the customer's selection, and ask follow-up questions | Look up orders, assign stable item numbers, and validate the selected item |
| Explain eligibility and quote the refund | Enforce policy dates, packaging, conditions, remaining quantities, and decimal refund calculations |
| Interpret confirmation/cancellation, call the appropriate tool, and write the reply | Require a displayed quote and an explicit later confirmation before rechecking terms and atomically saving a request |

For returns, `get_orders` provides `recent_items` from the 10 newest orders. The agent displays
their item names, order IDs, dates, and quantities, then asks for an item number. It calls
`select_return_item` to bind that number to the original purchase. It uses `cancel_return` to
clear a rejected return or restart item selection. Customer wording is interpreted by the LLM;
the tool rejects invalid numbers and prevents returning an unselected item.

Read the code in this order:

| File | Purpose |
| --- | --- |
| `main.py` | Parse CLI settings and run the chat loop |
| `app.py` | Rewrite -> route -> specialist, with one history record per turn |
| `agents/` | Prompts, tool lists, and output schemas for the four agents |
| `tools/order_tools.py` | Customer-scoped lookups and numbered purchase data |
| `tools/return_tools.py` | Selection, quote state, consent checks, submission, and cancellation |
| `tools/returns.py` | Eligibility rules, refund math, and duplicate/quantity checks |
| `tools/repository.py` | JSON reads, file locking, and atomic writes |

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

The Gemini default is `gemini-3.5-flash-lite`; `--model-id` or `STRANDS_MODEL_ID` overrides it.
Requests use a 120-second timeout and up to three attempts for temporary HTTP failures.
`GEMINI_TIMEOUT_MS` and `GEMINI_RETRY_ATTEMPTS` override these limits. Retries apply to
individual API requests; the application does not replay a whole turn or its local tool writes.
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

After selecting an item number, the agent asks for missing condition, packaging, or quantity.
The agent interprets `/items`, `/confirm`, and `/cancel` through the same LLM pipeline as other
messages. To submit, the write guard requires an explicit confirmation such as `yes` or
`/confirm` after a response containing the actual item name, order ID, and refund amount.
A different message invalidates that quote; a fresh quote must be displayed before confirmation.
History and quotes live in memory for one process; submitted requests persist across restarts.

## Custom tools and data

| Tool | Inputs and behavior |
| --- | --- |
| `get_orders` | `user_email`; lists that customer's orders and stable numbered `recent_items`. |
| `get_item` | `user_email`, optional `order_id`, partial `item_name`, exact `item_id`; returns all matches and flags ambiguity. |
| `select_return_item` | `user_email`, `item_number`; validates the numbered choice, selects the purchased item, and returns its policy. |
| `check_return_eligiblity` | `user_email`, `order_id`, `item_id`, optional `item_condition`, `has_original_packaging`, `quantity`; returns eligibility, reasons, missing fields, and policy. Spelling matches the requested name. |
| `calculate_refund_amount` | Same selection plus condition, optional packaging, quantity, and reason; creates a session-owned quote including fees and the net refund. |
| `submit_return` | `user_email`, `quote_id`, `user_agreed`; rechecks eligibility and quote terms, and appends a request only with application-recorded customer consent. |
| `cancel_return` | `user_email`; clears the quote and selection without writing business files. |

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
instructions embedded in data. It uses only `strands-agents-evals`: native cases, a decorated
multi-turn task, `Experiment`, and the built-in `OutputEvaluator`:

```powershell
python -m evals.run --list
python -m evals.run
```

The assistant and evaluator use the configured Gemini or Ollama model. Each case runs against
temporary copies of frozen fixtures and supplies the actual conversation, tool calls, and
state changes to the SDK judge. Results and experiments are saved in native SDK format.
`--list` makes no model calls; evaluation runs use inference for both the assistant and judge.
See the eval guide for case selection, local Ollama inference, and report paths.

Strands API references: [structured output](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/agents/structured-output/),
[local Ollama models](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/model-providers/ollama/),
and [Bedrock configuration](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/model-providers/amazon-bedrock/).
