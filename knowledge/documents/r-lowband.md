# Checklist: Designing checkout for slow connections

Bartime Debrief library.

## Page weight

Keep the checkout page under 200 kilobytes. Drop large images and third-party scripts from the payment step. Show text and buttons first and let everything else arrive later or not at all.

## Fewer steps

Ask only for what the order needs. Fill in the town from the previous order, use the phone number as the account and never force registration before payment.

## Save progress

Store each field on the device as it is typed, so a dropped connection loses nothing. When the shopper returns, take them to where they were.

## Retries

Retry payments safely with a unique request key so that nobody is charged twice. Disable the pay button after one tap and say what is happening in plain words. Never show a blank spinner for more than a few seconds.

## Confirmation

Send the receipt by SMS as well, because the confirmation page is where connections most often fail. Give an order number early enough that the shopper has it even if the last page never loads.

## Testing

Test on a mid-range Android phone on a throttled connection, not on office Wi-Fi. Switch the network off halfway through payment and see what the shopper is told.
