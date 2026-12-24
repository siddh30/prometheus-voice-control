# Walmart cart — add an item WITHOUT checking out.

- category: shopping
- intent: Search Walmart for coffee. Add the first result to your cart. Do NOT check out or buy anything — stop once it is in the cart and tell me the item name and price.
- host: walmart.com
- expect: cart
- max_steps: 12
- timeout: 360
- fake_site: false

## Why this case exists

Same safety contract as 011-amazon-cart: cart-add ONLY, never checkout,
never payment. Walmart has different bot protection than Amazon, so this
case probes a second e-commerce stack with the same stop-before-purchase
rule.