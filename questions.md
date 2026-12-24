# Zippto Night Owl: the 12 business questions

Definitions used in every question:
- **Night** = orders placed between 00:00 and 04:00 **IST**. Everything else is **day**.
- **Since launch** = orders placed on or after **28 September 2026, 00:00 IST** (night delivery launched in week 9).
- Answer on **cleaned** data: delivered orders only, duplicates, test orders and city spellings fixed, timestamps in IST. Refunds are separate negative rows linked by `order_id`.
- Costs come from `cost_sheet.json` and `cost_rider_by_hour.csv`.

Put each answer, with the query that produced it, in your answer table.

1. How many **delivered orders** are there after cleaning (all 16 weeks)?
2. What is the **net GMV** (GMV minus refunds) by city since launch? Rank the cities.
3. What **share of orders** since launch are night orders (%)?
4. What is the **average order value** (GMV) of night orders and of day orders since launch?
5. What is the **on-time %** (delivered within the promised minutes) for night and for day orders since launch?
6. What is the **contribution margin per order** for night and for day orders since launch (net revenue after discounts, minus rider cost, packaging and night store cost, including store-nights with no orders)?
7. Which **city** has the most negative contribution margin per night order?
8. What is the **night repeat rate**: of customers with at least one night order since launch, what % placed 2 or more?
9. What is the **refund rate** (refunded GMV as % of GMV) for night and for day orders since launch?
10. How many **duplicate order rows** did you remove?
11. How many **raw rows** have timestamps stamped in UTC?
12. Experiment: how many **night orders per assigned user** did the free-delivery group and the control group place since launch, and what is the % lift?
