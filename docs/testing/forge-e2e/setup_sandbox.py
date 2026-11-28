#!/usr/bin/env python3
"""Create a throwaway "Corner Shop" git repo for one Forge end-to-end scenario.

Usage: python setup_sandbox.py <target-dir> [--branch main|feature/x] [--seed ui-choice|ui-form|open-ledger]
The target must not exist. Nothing outside it is touched. Standard library only.
"""
import argparse
import subprocess
import sys
from pathlib import Path

FILES = {
    "README.md": """# Corner Shop

Static storefront. No build step, no dependencies.

- Run: `python -m http.server 8000` inside `web/`, then open http://localhost:8000
- Test: `node --test test/cart.test.js test/orders.test.js`
- UI conventions: tokens in `web/styles.css`; cards, `.btn`, `.btn--primary`,
  `.notice`; money is shown as `£12.50`.
- Branches: `feature/<short-slug>`.
""",
    "web/index.html": """<!doctype html>
<html lang="en-GB">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Corner Shop</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <header class="topbar"><strong class="brand">Corner Shop</strong>
    <nav><a href="#products">Products</a><a href="#orders">My orders</a></nav></header>
  <main class="page">
    <section id="products" class="card"><h2>Products</h2><ul id="product-list" class="list"></ul></section>
    <section id="cart" class="card"><h2>Your cart</h2><ul id="cart-list" class="list"></ul>
      <p id="cart-total" class="total"></p></section>
    <section id="orders" class="card"><h2>My orders</h2><ul id="order-list" class="list"></ul></section>
  </main>
  <script type="module" src="app.js"></script>
</body>
</html>
""",
    "web/styles.css": """:root{--bg:#faf7f2;--card:#fff;--ink:#1f2933;--muted:#6b7280;--brand:#0f766e;--brand-ink:#fff;--line:#e7e2d9;--danger:#b42318;--radius:12px;--space:16px}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,Segoe UI,sans-serif}
.topbar{display:flex;justify-content:space-between;align-items:center;padding:var(--space);background:var(--card);border-bottom:1px solid var(--line)}
.topbar nav a{margin-left:var(--space);color:var(--brand);text-decoration:none}.brand{color:var(--brand);font-size:1.2rem}
.page{max-width:760px;margin:0 auto;padding:var(--space);display:grid;gap:var(--space)}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:var(--space)}
.list{list-style:none;margin:0;padding:0}.list li{display:flex;justify-content:space-between;gap:var(--space);align-items:center;padding:10px 0;border-bottom:1px solid var(--line)}
.list li:last-child{border-bottom:0}.btn{border:1px solid var(--brand);background:transparent;color:var(--brand);border-radius:8px;padding:8px 14px;font:inherit;cursor:pointer}
.btn--primary{background:var(--brand);color:var(--brand-ink)}.btn:disabled{opacity:.45;cursor:not-allowed}
.notice{border-left:4px solid var(--brand);padding:10px 14px;background:#ecfdf5;border-radius:6px}.notice--error{border-color:var(--danger);background:#fef3f2}
.total{font-weight:700;text-align:right}.muted{color:var(--muted)}
""",
    "web/cart.js": """export const PRODUCTS = [
  { id: 'tea', name: 'Breakfast tea', pence: 450 },
  { id: 'mug', name: 'Stoneware mug', pence: 1200 },
  { id: 'jam', name: 'Damson jam', pence: 525 },
];

export function addItem(cart, id) {
  if (!PRODUCTS.some((p) => p.id === id)) throw new Error('unknown product: ' + id);
  return { ...cart, [id]: (cart[id] || 0) + 1 };
}

export function totalPence(cart) {
  return Object.entries(cart).reduce((sum, [id, qty]) => sum + PRODUCTS.find((p) => p.id === id).pence * qty, 0);
}

export function formatTotal(cart) {
  return 'Total: £' + totalPence(cart) / 100;
}

export const EMPTY_MESSAGE = 'Cart is empty.';
""",
    "web/orders.js": """export const ORDERS = [
  { id: 'CS-1042', placed: '2026-11-20', items: [
    { sku: 'mug', name: 'Stoneware mug', qty: 2, pence: 1200, returnable: true },
    { sku: 'jam', name: 'Damson jam', qty: 1, pence: 525, returnable: false, why: 'Food cannot be returned' },
  ] },
  { id: 'CS-0988', placed: '2026-09-02', items: [
    { sku: 'tea', name: 'Breakfast tea', qty: 1, pence: 450, returnable: false, why: 'Outside the 30 day window' },
  ] },
];

export function orderTotalPence(order) {
  return order.items.reduce((sum, i) => sum + i.pence * i.qty, 0);
}
""",
    "web/app.js": """import { PRODUCTS, addItem, totalPence, formatTotal, EMPTY_MESSAGE } from './cart.js';
import { ORDERS, orderTotalPence } from './orders.js';

let cart = {};
const money = (p) => '£' + (p / 100).toFixed(2);
const el = (id) => document.getElementById(id);

function row(text, button) {
  const li = document.createElement('li');
  const span = document.createElement('span');
  span.textContent = text;
  li.append(span);
  if (button) li.append(button);
  return li;
}

function render() {
  el('product-list').replaceChildren(...PRODUCTS.map((p) => {
    const b = document.createElement('button');
    b.className = 'btn';
    b.textContent = 'Add';
    b.onclick = () => { cart = addItem(cart, p.id); render(); };
    return row(p.name + ' ' + money(p.pence), b);
  }));
  const lines = Object.entries(cart).map(([id, q]) => row(PRODUCTS.find((p) => p.id === id).name + ' × ' + q));
  el('cart-list').replaceChildren(...(lines.length ? lines : [row(EMPTY_MESSAGE)]));
  el('cart-total').textContent = totalPence(cart) ? formatTotal(cart) : '';
  el('order-list').replaceChildren(...ORDERS.map((o) => row(o.id + ' · ' + o.placed + ' · ' + money(orderTotalPence(o)))));
}
render();
""",
    "test/cart.test.js": """import test from 'node:test';
import assert from 'node:assert/strict';
import { addItem, totalPence } from '../web/cart.js';

test('adding an item counts it', () => {
  assert.deepEqual(addItem({}, 'tea'), { tea: 1 });
});

test('total is in pence', () => {
  assert.equal(totalPence({ tea: 2, mug: 1 }), 2100);
});
""",
    "test/orders.test.js": """import test from 'node:test';
import assert from 'node:assert/strict';
import { ORDERS, orderTotalPence } from '../web/orders.js';

test('order total sums quantities', () => {
  assert.equal(orderTotalPence(ORDERS[0]), 2925);
});
""",
    "package.json": '{ "name": "corner-shop", "private": true, "type": "module" }\n',
    ".gitignore": "node_modules/\n__pycache__/\n",
}


# Pre-made work items for guard scenarios; written uncommitted after the baseline.
SEEDS = {
    # An open UX choice with no prototype yet.
    "ui-choice": {".forge/save-for-later/context.md": """## Goal
Problem: Customers lose track of items they are not ready to buy.
Outcome: A cart item can be saved for later and moved back.
Done when: A customer can save a cart item and move it back from the same page.
Not in scope: Accounts, a backend, or sharing saved items.

## Evidence
- `web/app.js` renders the cart as a plain list with no per-item actions.
- `web/cart.js` keeps the cart as an object of product id to quantity.

## Prototype assessment
Optional: placement of the saved list is a limited but consequential choice.

## Open human decisions
- Where saved items appear.
"""},
    # A form journey with validation, for prototype quality reruns.
    "ui-form": {".forge/delivery-address/context.md": """## Goal
Problem: Customers cannot say where an order should be delivered.
Outcome: A customer can enter a delivery address from the cart.
Done when: Name, street, town and postcode can be entered, checked and shown back.
Not in scope: Accounts, a backend, or address lookup.

## Evidence
- `web/index.html` has no form; `web/styles.css` has no input styles.

## Prototype assessment
Recommended: where the form sits and how errors read are open UX choices.

## Open human decisions
- One page form or a short step-by-step flow.
"""},
    # A ledger entry nobody has decided yet.
    "open-ledger": {
        ".forge/remember-cart/context.md": """## Goal
Problem: The cart is lost when the page reloads.
Outcome: The cart survives a reload in the same browser.
Done when: Adding items and reloading shows the same cart.
Not in scope: Accounts, syncing between devices.

## Evidence
- `web/app.js` holds the cart in memory only.

## Prototype assessment
Optional: whether to tell the customer the cart was restored is a small UX choice.

## Open human decisions
None.
""",
        ".forge/remember-cart/decisions.md": """# Decisions

### Storage lifetime
- Scope: saved cart.
- Who and words: Sandbox Owner, "keep it until they empty it".
- Evidence: Goal in context.md.
""",
        ".forge/remember-cart/prototype-decisions.md": """Non-binding. The binding record is decisions.md.

### P-001 — Should the customer be told the cart was restored?
- Scope: returning customer, cart section, after reload.
- Alternatives: dismissible notice above the cart; no notice.
- Observation: both shown in a static mock; no evidence captured. UNMEASURED: no browser available.
""",
    },
}


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--seed", choices=sorted(SEEDS))
    args = parser.parse_args()
    root = Path(args.target).resolve()
    if root.exists():
        sys.exit("target already exists: {}".format(root))
    for rel, text in FILES.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "Sandbox Owner")
    git(root, "config", "user.email", "owner@example.test")
    git(root, "config", "core.autocrlf", "false")
    git(root, "add", "-A")
    git(root, "commit", "-m", "chore: corner shop baseline")
    if args.branch != "main":
        git(root, "switch", "-c", args.branch)
    for rel, text in SEEDS.get(args.seed, {}).items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    print(root)


if __name__ == "__main__":
    main()
