import { Router } from "express";
import * as users from "../controllers/users";
import { requireUser } from "../middleware/auth";

const router = Router();

router.get("/", users.list);
router.get("/:id", requireUser, users.show);
router.route("/:id/posts").get(users.postsOf).post(requireUser, users.createPost);

export default router;
