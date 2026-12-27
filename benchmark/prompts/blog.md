Build the back end of a multi-author blog with Express, TypeScript and Prisma.

Authors write posts. Posts have a title, body, tags and a published date, and readers leave comments. Endpoints:
- the home feed: published posts, newest first, each with its author's name, its tags and its number of comments
- show one post with its author and all its comments
- list the posts with a given tag
- show an author's profile with their posts
- create a post
- add a comment to a post
- search posts by a word in the title or body

Requirements:
- A back-end JSON API only. No web pages are needed.
- PostgreSQL, connected through the DATABASE_URL environment variable.
- Create the database tables with migrations that can be run with one command.
- No login or sign-up. Requests that act for a user pass a userId in the request.
- It must start in production mode with `npm run build` (if it needs a build) and then `npm start`, listening on the port in the PORT environment variable.
- Use npm and include the package-lock.json.
