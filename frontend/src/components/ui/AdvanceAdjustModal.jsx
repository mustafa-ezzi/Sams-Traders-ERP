import Button from "./Button";
import { formatDecimal } from "../../utils/format";

const AdvanceAdjustModal = ({
  open,
  partyLabel,
  invoiceAmount,
  advanceAmount,
  onSkip,
  onApply,
}) => {
  if (!open) return null;

  const applyAmount = Math.min(
    Number(invoiceAmount) || 0,
    Number(advanceAmount) || 0,
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/35 p-4 backdrop-blur-md dark:bg-black/60">
      <div className="w-full max-w-md rounded-[30px] border border-white/65 bg-white/92 p-6 shadow-[0_30px_100px_-32px_rgba(15,23,42,0.5)] dark:border-slate-700 dark:bg-slate-900/95 dark:shadow-[0_30px_100px_-32px_rgba(0,0,0,0.65)]">
        <h3 className="text-lg font-bold text-slate-900 dark:text-slate-100">
          Apply advance payment?
        </h3>
        <p className="mt-2 text-sm leading-6 text-slate-500 dark:text-slate-400">
          This {partyLabel} has an unused advance of {formatDecimal(advanceAmount)}.
          This invoice is {formatDecimal(invoiceAmount)}. Do you want to adjust{" "}
          {formatDecimal(applyAmount)} of that advance against this invoice?
        </p>
        <div className="mt-6 flex justify-end gap-3">
          <Button variant="secondary" type="button" onClick={onSkip}>
            No
          </Button>
          <Button type="button" onClick={onApply}>
            Yes, apply
          </Button>
        </div>
      </div>
    </div>
  );
};

export default AdvanceAdjustModal;
