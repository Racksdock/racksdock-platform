# Payments

How credits are added to an account. Settings are environment variables of `racksdock-marketplace`.

Credits are US dollar cents on the account; running instances are metered per minute against them (`services/billing.py`).
Three ways to add credits (`services/payments/`, routes under `/v1/billing`, all written to the `deposits` table with the
native amount, the rate used and the chain or processor reference):

- **TAO**, sent straight to a treasury coldkey. Install the SDK with `pip install "racksdock-platform[tao]"` and set `RACKSDOCK_TAO_TREASURY=<ss58>`: a wallet you keep cold; the platform
  only reads the chain and never holds a key that can spend. A user links the coldkey they pay from by signing a challenge
  (a browser wallet extension or `btcli wallet sign`), then sends any amount. A watcher thread reads finalized blocks on
  the payment network and credits each transfer at the TAO price when it is final: the median of CoinGecko, Kraken and
  Binance, or `RACKSDOCK_TAO_USD=<price>` to pin it on a test network. A transfer from a wallet nobody linked is kept as
  `unmatched` and credited the moment that wallet is linked, or assigned by the operator with
  `POST /v1/admin/deposits/{id}/assign`. A chain that was not read before starts at its current block;
  `RACKSDOCK_TAO_START_BLOCK` scans history instead.

  The payment network is `RACKSDOCK_CHAIN_NETWORK`, the subnet's chain, unless `RACKSDOCK_TAO_NETWORK` names another:
  `RACKSDOCK_TAO_NETWORK=finney` takes mainnet TAO while the subnet is still registered on a test network. One network is
  read at a time. Each deposit's reference starts with its network and the last block read is kept per network, so the
  setting can be changed and changed back: transfers on the network that is not read give no credits, and free credits
  are off by default as soon as either network is mainnet. Leave `RACKSDOCK_TAO_USD` unset on mainnet, and give mainnet
  its own treasury: a coldkey whose seed never touched this server.
- **Other coins** through NOWPayments' hosted checkout. Set `RACKSDOCK_NOWPAYMENTS_API_KEY` and
  `RACKSDOCK_NOWPAYMENTS_IPN_SECRET` from its dashboard (Settings > Payments > IPN), and `RACKSDOCK_NOWPAYMENTS_SANDBOX=1`
  to use its sandbox. Its IPN calls `{RACKSDOCK_BASE_URL}/v1/billing/webhooks/nowpayments`, or `RACKSDOCK_NOWPAYMENTS_IPN_URL`
  when set (for example the console's https proxy of that path); the signature is checked and the payment is re-read from the
  NOWPayments API before anything is credited. A partial payment credits the share that arrived. The customer returns to
  `{RACKSDOCK_UI_URL}/billing`.
- **Free credits** (`POST /v1/billing/credits/purchase`, or method `free`): on everywhere except mainnet;
  `RACKSDOCK_FREE_CREDITS=0|1` overrides.

`RACKSDOCK_MIN_DEPOSIT_CENTS` (default 1000) is the minimum for TAO and crypto. `GET /v1/admin/deposits?status=unmatched`
lists transfers waiting for an owner and `GET /v1/admin/payments` shows what is enabled and the watcher's last block.
