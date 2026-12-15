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

Requires Python 3.10+ and [Ollama](https://ollama.com/download/windows). By default, all four
Strands agents use a model running on your machine. No AWS account or API key is required.
The default model is `gemma4:e2b`, which is already installed on this machine.
In PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
ollama pull gemma4:e2b  # Only needed if the model is not already installed.
```

Start the Ollama desktop app, or run its server in another terminal:

```powershell
ollama serve
```

Then start the assistant:

```powershell
python main.py --email alice.chen@example.com --trace
```

`--model-id`/`STRANDS_MODEL_ID` can select another installed model that supports tool calling.
`--ollama-host`/`OLLAMA_HOST` defaults to `http://127.0.0.1:11434`. The startup check reports
an unavailable server, missing model, or unsupported tool calling before entering the chat.
Inference stays on the selected Ollama server. Downloading a new model requires internet
access once. CPU inference can take a while, especially for the first request.

Bedrock remains available only when explicitly selected:

```powershell
python main.py --provider bedrock --email alice.chen@example.com --model-id YOUR_BEDROCK_MODEL_ID
```

Only the Bedrock option requires AWS credentials and model access. Set `AWS_PROFILE` to a
configured profile if using that option. `STRANDS_PROVIDER` can also select the provider;
its default is `ollama`. You can inject any Strands model through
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

Strands API references: [structured output](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/agents/structured-output/),
[local Ollama models](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/model-providers/ollama/),
and [Bedrock configuration](https://strandsagents.com/latest/documentation/docs/user-guide/concepts/model-providers/amazon-bedrock/).
