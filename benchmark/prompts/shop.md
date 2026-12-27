Build the back end of a small online shop with Express, TypeScript and Drizzle ORM.

Products have a name, description, price, stock and a category. Customers place orders with one or more products and can review products they bought. Endpoints:
- list products, with optional filters for category and price range and a text search on the name
- show one product with its reviews and average rating
- list categories with the number of products in each
- place an order (check and reduce the stock)
- list a customer's orders with their items and totals
- add a review to a product
- show the best-selling products of the last 30 days

Requirements:
- A back-end JSON API only. No web pages are needed.
- PostgreSQL, connected through the DATABASE_URL environment variable.
- Create the database tables with migrations that can be run with one command.
- No login or sign-up. Requests that act for a user pass a userId in the request.
- It must start in production mode with `npm run build` (if it needs a build) and then `npm start`, listening on the port in the PORT environment variable.
- Use npm and include the package-lock.json.
