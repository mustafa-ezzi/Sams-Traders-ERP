export const MONEY_DECIMALS = 4;

export const formatDecimal = (value) => {
  const numberValue = Number(value);

  if (Number.isNaN(numberValue)) {
    return "0.0000";
  }

  return numberValue.toFixed(MONEY_DECIMALS);
};

/** @deprecated Prefer invoiceDownloadFilename from InvoicePrintLayout */
export const salesInvoicePdfTitle = (invoiceNumber, businessName = "Invoice") => {
  const slug =
    String(businessName || "Invoice")
      .trim()
      .replace(/[^\w\s-]/g, "")
      .replace(/\s+/g, "-")
      .replace(/-+/g, "-")
      .replace(/^-|-$/g, "") || "Invoice";
  const digits = String(invoiceNumber || "").match(/(\d+)/g);
  const seq = digits?.length ? digits[digits.length - 1] : "0001";
  return `${slug}-${seq}`;
};

/** e.g. 30000 -> "30,000.0000", 300000 -> "300,000.0000" */
export const formatMoney = (value) => {
  const numberValue = Number(value);

  if (Number.isNaN(numberValue)) {
    return "0.0000";
  }

  return numberValue.toLocaleString("en-US", {
    minimumFractionDigits: MONEY_DECIMALS,
    maximumFractionDigits: MONEY_DECIMALS,
  });
};

const BELOW_TWENTY = [
  "",
  "One",
  "Two",
  "Three",
  "Four",
  "Five",
  "Six",
  "Seven",
  "Eight",
  "Nine",
  "Ten",
  "Eleven",
  "Twelve",
  "Thirteen",
  "Fourteen",
  "Fifteen",
  "Sixteen",
  "Seventeen",
  "Eighteen",
  "Nineteen",
];

const TENS = [
  "",
  "",
  "Twenty",
  "Thirty",
  "Forty",
  "Fifty",
  "Sixty",
  "Seventy",
  "Eighty",
  "Ninety",
];

const chunkToWords = (n) => {
  if (n === 0) return "";
  if (n < 20) return BELOW_TWENTY[n];
  if (n < 100) {
    const remainder = n % 10;
    return remainder
      ? `${TENS[Math.floor(n / 10)]} ${BELOW_TWENTY[remainder]}`
      : TENS[Math.floor(n / 10)];
  }
  const remainder = n % 100;
  const head = `${BELOW_TWENTY[Math.floor(n / 100)]} Hundred`;
  return remainder ? `${head} ${chunkToWords(remainder)}` : head;
};

const integerToWords = (n) => {
  if (n === 0) return "Zero";

  const scales = [
    { value: 1_000_000_000, label: "Billion" },
    { value: 1_000_000, label: "Million" },
    { value: 1_000, label: "Thousand" },
  ];

  let remaining = n;
  const parts = [];

  for (const scale of scales) {
    if (remaining >= scale.value) {
      const count = Math.floor(remaining / scale.value);
      remaining %= scale.value;
      parts.push(`${chunkToWords(count)} ${scale.label}`);
    }
  }

  if (remaining > 0) {
    parts.push(chunkToWords(remaining));
  }

  return parts.join(" ").replace(/\s+/g, " ").trim();
};

/** e.g. 30000.1234 -> "Rupees Thirty Thousand and 1234/10000 Only" */
export const amountInWords = (value, currencyLabel = "Rupees") => {
  const numberValue = Number(value);
  if (Number.isNaN(numberValue)) {
    return `${currencyLabel} Zero Only`;
  }

  const rounded = Math.round(numberValue * 10000) / 10000;
  const whole = Math.floor(Math.abs(rounded));
  const fraction = Math.round((Math.abs(rounded) - whole) * 10000);

  let words = integerToWords(whole);

  if (fraction > 0) {
    words = `${words} and ${String(fraction).padStart(4, "0")}/10000`;
  }

  return `${currencyLabel} ${words} Only`;
};
