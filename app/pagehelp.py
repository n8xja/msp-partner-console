"""Contextual help for each page: what the data includes and, just as important, what it leaves out.

Each function returns Markdown. Settings are read from config so the text always matches
how this installation is set up.
"""
from . import config

FLEX, TERM, TRIAL = config.LABEL_FLEX, config.LABEL_TERM, config.LABEL_TRIAL
DAY = config.ordinal(config.BILLING_DAY)
STALE = config.FIREWALL_STALE_DAYS


def flex_changes():
    return f"""
**What this page compares**

- **Billed:** the quantities on the most recent monthly usage report Sophos has published.
- **Live:** today's counts, taken from Sophos Central in the latest daily collection.
- A row appears only where the two differ. Use it before the {DAY} to adjust what you charge each customer.

**What's included**

- **Users & servers** (and other per-customer products) for **{FLEX}** customers.
- **Firewall {FLEX} subscriptions**, matched by serial number, for any customer type.
- **Firewall live counts** only for units that reported to Central in the last {STALE} days (`FIREWALL_STALE_DAYS`).
  A unit that stopped reporting shows as 0 live, with a note that it may drop off the next bill.

**What's not included**

- Anything where billed and live already match.
- **{TERM}** and **{TRIAL}** customers' users and servers. They aren't billed monthly. Their firewalls do appear
  if they carry a {FLEX} subscription.
- Firewall **term** licenses and base licenses. They are prepaid, so they never change the monthly bill.
- Extra devices on products Sophos bills **once per tenant** ({", ".join(config.ONE_PER_TENANT_PRODUCTS) or "none set"};
  `ONE_PER_TENANT_PRODUCTS`). These count as 1 live whenever any are in use; the Note shows the real device count.
- Products on the usage report that Central doesn't give a live count for. These can't be compared, so they're left off.
- The current month's report. Sophos publishes it after the month ends.

**Watch for**

- If the latest collection says some tenant calls were **skipped** (see Data status), those customers' live counts
  couldn't be read, so their lines can wrongly show as dropping to 0. Check before lowering anyone's charge.

**How to read the money columns**

- **Unit price** is Sophos's price to you, taken from that customer's line on the report.
- If the customer has no line for that product yet, the console estimates it from the typical price other customers
  pay for the same product (shown as "Estimate"). If no one has it, the price is blank and the impact shows as $0.
- **Monthly impact** = change × unit price. Your own price to the customer isn't known to the console.

**Default filter**

The customer-type filter starts on **{FLEX}** only. Clear it to see firewall rows for other customer types.
"""


def firewall_checks():
    return f"""
**What this page shows**

Firewalls with a licensing problem, one row per firewall serial, most urgent first. It combines three sources:

- The latest monthly usage report (what you're billed)
- The firewalls registered in Central (connected or not, HA role)
- Each firewall's licenses

**The checks, in priority order**

1. **Paying twice:** a {FLEX} subscription while a term license is still running.
2. **Billed while offline:** on the bill but not connected to Central.
3. **No protection:** connected, but with no current {FLEX}, term or trial subscription.
   Priority 3 for {FLEX} customers; priority 4 (monitor only) for others.
4. **New {FLEX} subscription:** has a {FLEX} subscription but wasn't on the last report, so expect it on the next bill.
5. **Stale {FLEX} subscription:** a {FLEX} subscription on a unit not seen for more than {STALE} days.
6. **Billed, not managed in Central:** on the bill but not registered for Central management.

**Two different "types"**

- **Customer type** is how the customer's tenant is billed ({FLEX}, {TERM} or {TRIAL}).
- **Firewall license** is the license on that firewall: {FLEX}, {TERM} (with its end date), {TRIAL}, or None.
- They are independent. A {FLEX} customer can own a firewall on a {TERM} license, and the other way round.
- **Billed for** names the products on the usage report for that serial, so you can see what the charge actually is.

**What's not included**

- Firewalls with no problem. A firewall that's correctly licensed doesn't appear at all.
- **HA standby units** whose primary is licensed. Sophos often licenses only one unit of a pair, so the standby counts as covered.
- **Base licenses.** Every firewall has one, but it doesn't provide protection, so it's ignored.
- **Expiry dates.** Those are on the Renewals tab.
- Older usage reports. Only the most recent report is used for "billed".
"""


def firewall_renewals():
    w, hide = config.FIREWALL_RENEWAL_WINDOW_DAYS, config.FIREWALL_EXPIRED_HIDE_DAYS
    return f"""
**What this page shows**

Firewall **term** subscriptions and when they end, so you can quote renewals in time.

- **One row per firewall**, and one row per HA pair.
- Each row shows the subscription that **ends first**. The firewall's other subscriptions and their end dates are in the same row.
- If a subscription has been **renewed**, the new end date is used and the old expired one is ignored.
- Rows are grouped by status: expired, due within 30 days, due in 31–60 days, due within {w} days.

**What's not included**

- Firewalls whose last term subscription ended **more than {hide} days ago** (`FIREWALL_EXPIRED_HIDE_DAYS`).
- Firewalls that **moved to {FLEX}** after their term ended. They're covered by the monthly subscription.
- Firewalls that **haven't reported to Central for more than {STALE} days** (`FIREWALL_STALE_DAYS`).
  They're treated as retired, even if their license hasn't expired yet.
- **Base licenses.** Every firewall has one, and it says nothing about protection or renewal.
- {FLEX} (monthly) subscriptions, which don't expire, and **trial** subscriptions.
- Firewalls with only a base license. They have nothing to renew; the Licensing checks tab flags them as No protection.
- Renewals more than **{w} days** away (`FIREWALL_RENEWAL_WINDOW_DAYS`), until you tick "Show beyond {w} days".

The expander at the bottom of this tab shows how many firewalls were left off for each reason, and which licenses
were treated as base licenses.
"""


def license_renewals():
    w, hide = config.LICENSE_RENEWAL_WINDOW_DAYS, config.LICENSE_EXPIRED_HIDE_DAYS
    return f"""
**What this page shows**

**Term** licenses for everything except firewalls (endpoint, server, email, MDR and so on), so you can quote renewals in time.

- **One row per customer per product.** The row shows the end date of the license that ends first.
- If a customer has more than one current license for the same product, the later ones are listed in **Note**.
- If a license has been **renewed**, the new end date is used and the old expired one is ignored.
- **Licensed** is the quantity on the license. **In use** is Sophos's current count of what's using it, which helps
  size the renewal.
- Rows are grouped by status: expired, due within 30 days, due in 31–60 days, due within {w} days.

**Customer type and license type are separate**

- **Customer type** is how the customer's tenant is billed.
- This page lists only **term** licenses, whatever the customer type. A {FLEX} customer can still hold term licenses.

**What's not included**

- **Firewall** licenses. They're on the Firewalls page, Renewals tab. The expander at the bottom shows which products
  were treated as firewall products.
- **{FLEX}** (monthly) licenses, which don't expire, and **trial** licenses.
- Licenses that ended **more than {hide} days ago** (`LICENSE_EXPIRED_HIDE_DAYS`).
- Expired licenses for customers who are **now billed monthly ({FLEX})**. They're assumed to have moved to {FLEX}.
- Renewals more than **{w} days** away (`LICENSE_RENEWAL_WINDOW_DAYS`), until you tick "Show beyond {w} days".
- Tenants Sophos wouldn't let the console read on the latest collection (see Data status).
- Anything before this page was installed. End dates are collected from then on.
"""


def trends():
    groups = ", ".join(config.GROUP_PREFIXES)
    g = (f"\n**Group call-outs ({groups})**\n\n"
         "- These combine every tenant whose name starts with that prefix. The individual tenants are still listed in the "
         "customer table.\n"
         "- **With costs** is for your own use. **License counts** has quantities only, no prices, so it's safe to send "
         "to the customer.\n") if groups else ""
    moves = "; ".join(f"{a} → {b}" for a, b in config.PRODUCT_MOVES)
    return f"""
**What this page shows**

How your monthly Sophos bill has changed, from the usage report published around each {DAY}. Pick a period of 3 to 24 months.
The comparison is between the **first and last month** of the period.

**What's included**

- Every line on the usage reports, for every customer on them: users, servers, firewalls, switches, access points and email.
- Costs are **Sophos's price to you**, as shown on the report.
- **Product lines** are grouped from the product names: Firewalls, Switches & APs, Email, MDR, XDR/EDR, and Endpoint & other.
- **What changed** names up to three products with the biggest change for each customer.
  Known upgrades ({moves or 'none set'}) show as one move instead of a loss plus a gain (`PRODUCT_MOVES`).
{g}
**What's not included**

- **Term licenses** of any kind. They're prepaid and never appear on the monthly usage report.
- Trials and anything else that isn't billed.
- The current month. Its report doesn't exist until Sophos publishes it after the month ends.
- Changes inside the period. A customer who grew and then shrank back shows as "No change" between the first and last months.
- What you charge your customers. Only Sophos's price to you is known.
"""


def data_status():
    return f"""
**What this page shows**

- **Recent data collections:** the last 30 runs, with start and finish times and any error. Collection runs daily at
  {config.COLLECT_HOUR}:00 server time (`COLLECT_HOUR`), or when someone clicks "Collect fresh data now".
- **Usage reports stored:** each month's report, how many lines it had, and when it was fetched. The two most recent
  reports are fetched again on every run, in case Sophos updates them.
- **Daily license snapshots:** how many days of live counts are stored.

**What's not included**

- History older than **{config.RETENTION_MONTHS} months** (`RETENTION_MONTHS`). It's deleted automatically.
- The names of tenants Sophos wouldn't let the console read (for example a customer that turned off partner access).
  The run's message says how many were skipped; to see their names, run `sudo docker compose logs collector | grep skipped` in the project folder.
- Sign-in activity. That's in the web container's log.
"""


def api_clients():
    return f"""
**What this page shows**

The tools on this server that read the tenant list through the **Tenant API**, and their keys.

- Each tool has its own key, created on the server with `bash add-api-client.sh add NAME`. The key is shown once
  and stored only as a hash, so it can't be shown again here.
- **Expires:** keys last {config.API_KEY_LIFETIME_DAYS} days (`API_KEY_LIFETIME_DAYS`). Keys due within 30 days are
  tinted amber; replace one with `bash add-api-client.sh rotate NAME`. The old key keeps working for
  {config.API_KEY_OVERLAP_DAYS} days (`API_KEY_OVERLAP_DAYS`) so you can update the tool.
- **Last used / Last IP:** when and from which container the tool last read the API (updated at most once a minute).
- **Revoke** stops all of a tool's keys immediately.

**What the API shares**

Each tenant's ID, name, display name, billing type, data region, API host, group (`GROUP_PREFIXES`), whether it's
**active** and **readable**, its first and last seen dates, and the codes of the Sophos products it has (for
example `XDR-MSP`; codes only). Nothing else.

**What's not included**

- Prices, costs, billing lines, license counts or dates, or firewall data. The API container can't read them at all.
- Any Sophos credential. Tools that need to call Sophos for a tenant still need their own.
- Tenants Sophos no longer returns are kept and marked inactive; the API leaves them out unless a tool asks for them.
  `bash purge-tenants.sh` removes them after {config.TENANT_PURGE_AFTER_DAYS} days (`TENANT_PURGE_AFTER_DAYS`),
  never sooner than 30.
- Anything newer than the last collection. The API shares the list as of the last daily collection.
"""

