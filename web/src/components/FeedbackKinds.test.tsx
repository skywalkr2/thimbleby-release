import "@testing-library/jest-dom/vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { fakeApi, renderApp } from "../test-utils";
import { FeedbackKinds } from "./FeedbackKinds";

function open(over: { any?: boolean; problem?: boolean } = {}) {
  fakeApi({ "GET changes/any": () => ({ any: over.any ?? false }) });
  const onClose = vi.fn();
  const onComment = vi.fn();
  const onProblem = vi.fn();
  renderApp(<FeedbackKinds onClose={onClose} onComment={onComment} onProblem={over.problem ? onProblem : undefined} />);
  return { user: userEvent.setup(), onClose, onComment, onProblem };
}

test("the kind of feedback is asked inside the one entry: an idea or comment always, a problem only with a report address, something missed once there is anything to miss (S-1367)", async () => {
  const { user, onComment, onClose } = open({ problem: false, any: false });
  expect(screen.getByRole("dialog", { name: "Send feedback" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Something isn't working" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "An idea or a comment" }));
  expect(onClose).toHaveBeenCalled();
  await waitFor(() => expect(onComment).toHaveBeenCalledTimes(1));
});

test("a problem and something missed are offered when they can be used", async () => {
  const { user, onProblem } = open({ problem: true, any: true });
  expect(await screen.findByRole("button", { name: /missed something/ })).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Something isn't working" }));
  await waitFor(() => expect(onProblem).toHaveBeenCalledTimes(1));
});
