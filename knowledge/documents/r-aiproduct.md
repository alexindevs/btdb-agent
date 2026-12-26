# Guide: Building an AI product on a small budget

Bartime Debrief library.

## Start without training a model

Use an existing model for the first version and spend your time on the problem around it. Train or fine-tune only when you can show, with examples, what the existing one gets wrong and that customers care.

## Write your test set early

Collect fifty real inputs with the answer you would accept for each. Run them after every change of model or prompt. Without this, you only notice that quality dropped when a customer tells you.

## Keep costs visible

Work out the cost of one customer action, not the monthly bill. Use a smaller model where it is good enough, store repeated answers and set a hard daily limit so a fault cannot run up a large bill.

## Plan for wrong answers

Models are confidently wrong sometimes. Decide which actions need a person to approve them, show where an answer came from and make correcting it easy. Never let the model alone do something that cannot be undone.

## Local languages and poor audio

Test with recordings from real phones in real places, with traffic and two languages in one sentence. Results on clean studio audio say very little. Get permission before recording anyone.

## When the provider fails

Services slow down, change prices and apply rate limits. Keep a second model you have tested and decide what the user sees while you wait.
