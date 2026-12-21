// k6 load test: hammer one product, prove zero oversell + measure p95.
// Run:  BASE_URL=http://localhost:8000 k6 run loadtest/flash_sale.js
// Setup seeds STOCK (default 100); VUS (default 200, try 1000) reserve once each.
// Env: VUS=1000 STOCK=100 k6 run loadtest/flash_sale.js
// Expected: exactly 100 x 200, 100 x 409, 0 oversell, error rate = 409s only.
import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const reserved = new Counter('reserved_ok');
const soldOut = new Counter('sold_out_409');
const BASE = __ENV.BASE_URL || 'http://localhost:8000';
const VUS = parseInt(__ENV.VUS || '200');
const STOCK = parseInt(__ENV.STOCK || '100');

export const options = {
  scenarios: {
    flash_sale: {
      executor: 'per-vu-iterations',
      vus: VUS,
      iterations: 1,
      maxDuration: '60s',
    },
  },
  thresholds: {
    http_req_duration: ['p(95)<500', 'p(99)<1000'],
  },
};

export function setup() {
  const res = http.post(`${BASE}/api/eval/setup`, JSON.stringify({
    store_id: 'load-store', product_id: 'hot-product', stock: STOCK, users: VUS,
  }), { headers: { 'Content-Type': 'application/json' } });
  check(res, { 'setup ok': (r) => r.status === 200 });
  return { users: res.json('users') };
}

export default function (data) {
  const user = data.users[(__VU - 1) % data.users.length];
  const res = http.post(`${BASE}/api/cart/reserve`, JSON.stringify({
    store_id: 'load-store', product_id: 'hot-product', qty: 1,
  }), {
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${user.token}`,
    },
  });
  if (res.status === 200) reserved.add(1);
  if (res.status === 409) soldOut.add(1);
  check(res, { '200 or clean 409': (r) => r.status === 200 || r.status === 409 });
}

export function teardown() {
  const res = http.get(`${BASE}/api/stores/load-store/products`);
  console.log(`final catalog: ${res.body} (available must be 0, never negative)`);
}
