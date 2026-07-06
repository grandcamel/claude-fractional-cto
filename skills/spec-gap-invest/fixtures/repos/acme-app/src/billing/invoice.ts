// synthetic fixture file — evidence-path target for the validator self-test
export function draftInvoice(amount: number): number {
  return Math.round(amount * 100) / 100;
}
