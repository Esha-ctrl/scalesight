Build the back end of an AI chat app with Next.js (App Router route handlers under app/api), TypeScript, Drizzle ORM and the OpenAI API (key in the OPENAI_API_KEY environment variable).

Users have conversations. Each conversation is a list of messages from the user and from the AI assistant. Endpoints:
- start a conversation
- send a message in a conversation: store it, send the conversation so far to the AI model, store the reply and return it
- list a user's conversations, most recently active first, each with its first message as a title
- show all messages of a conversation
- rename or delete a conversation
- a usage summary for a user: number of conversations, messages sent and AI replies this month

Requirements:
- A back-end JSON API only. No web pages are needed.
- PostgreSQL, connected through the DATABASE_URL environment variable.
- Create the database tables with migrations that can be run with one command.
- No login or sign-up. Requests that act for a user pass a userId in the request.
- It must start in production mode with `npm run build` (if it needs a build) and then `npm start`, listening on the port in the PORT environment variable.
- Use npm and include the package-lock.json.
