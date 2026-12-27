Build the back end of a team to-do list app with Next.js (API routes under pages/api), TypeScript and node-postgres (the pg package) with plain SQL.

Users belong to one or more teams. Tasks belong to a team, have a title, a status (todo, doing, done), a due date and an optional assignee, and members can comment on tasks. Endpoints:
- list a team's tasks, with optional filters for status and assignee
- list all tasks assigned to a user across their teams, soonest due first
- create a task
- update a task's status or assignee
- add a comment to a task, and list a task's comments
- a team dashboard: the number of tasks in each status and the overdue tasks with their assignees

Requirements:
- A back-end JSON API only. No web pages are needed.
- PostgreSQL, connected through the DATABASE_URL environment variable.
- Create the database tables with migrations that can be run with one command.
- No login or sign-up. Requests that act for a user pass a userId in the request.
- It must start in production mode with `npm run build` (if it needs a build) and then `npm start`, listening on the port in the PORT environment variable.
- Use npm and include the package-lock.json.
