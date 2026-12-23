/** Razorpay Checkout: the payment window hosted by Razorpay. Card and bank details are typed into Razorpay, never into our app.
 * Closing the window proves nothing about payment: the caller then asks OUR server, which asks Razorpay. */
export type Order = { attempt_id: string; order_id: string; key_id: string; amount: number; currency: string };

const SCRIPT = "https://checkout.razorpay.com/v1/checkout.js";
type Checkout = new (options: Record<string, unknown>) => { open: () => void };
const loaded = () => (window as unknown as { Razorpay?: Checkout }).Razorpay;

/** Loads Razorpay's script only when somebody actually pays. */
function loadScript(): Promise<Checkout> {
  return new Promise((resolve, reject) => {
    const ready = loaded();
    if (ready) return resolve(ready);
    const script = document.createElement("script");
    script.src = SCRIPT;
    script.onload = () => { const r = loaded(); if (r) resolve(r); else reject(new Error("The payment window could not be loaded.")); };
    script.onerror = () => { script.remove(); reject(new Error("The payment window could not be loaded.")); };
    document.body.appendChild(script);
  });
}

/** Opens the window and returns once it is closed (paid or not). */
export async function openCheckout(order: Order): Promise<void> {
  const Razorpay = await loadScript();
  await new Promise<void>((done) => {
    new Razorpay({
      key: order.key_id, order_id: order.order_id, amount: order.amount, currency: order.currency,
      name: "Institute subscription", handler: () => done(), modal: { ondismiss: () => done() },
    }).open();
  });
}
