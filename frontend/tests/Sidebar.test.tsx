// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Sidebar } from "../src/components/Sidebar";

afterEach(cleanup);

it("chooses a chat from the sidebar and closes the drawer", () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime: Infinity } },
  });
  client.setQueryData(["chats", "", "", "active"], {
    pageParams: [0],
    pages: [
      {
        items: [
          {
            id: 42,
            title: "Тестовый канал",
            chat_type: "channel",
            media_count: 17,
            indexing_status: "idle",
          },
        ],
        next_offset: null,
      },
    ],
  });
  const choose = vi.fn();
  const close = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <Sidebar
        account={{ id: 1, first_name: "Анна", last_name: null, username: null }}
        selected={null}
        choose={choose}
        refresh={vi.fn()}
        refreshing={false}
        open
        close={close}
        logout={vi.fn()}
        loggingOut={false}
      />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole("button", { name: /Тестовый канал/ }));
  expect(choose).toHaveBeenCalledWith(42);
  expect(close).toHaveBeenCalledOnce();
});
