Build the back end of a room-booking app for a co-working space with Next.js (App Router route handlers under app/api), TypeScript and Prisma.

Rooms have a name, a capacity and a list of amenities. People book a room for a time slot on a given day. Endpoints:
- list all rooms, with optional filters for minimum capacity and an amenity
- show one room with its bookings for a given day
- show the free slots of a room on a given day
- create a booking (a room cannot be booked twice for overlapping times)
- list the bookings of a user, newest first
- cancel a booking
- list every booking for a given day, with the room and the user's name, for the front desk

Requirements:
- A back-end JSON API only. No web pages are needed.
- PostgreSQL, connected through the DATABASE_URL environment variable.
- Create the database tables with migrations that can be run with one command.
- No login or sign-up. Requests that act for a user pass a userId in the request.
- It must start in production mode with `npm run build` (if it needs a build) and then `npm start`, listening on the port in the PORT environment variable.
- Use npm and include the package-lock.json.
