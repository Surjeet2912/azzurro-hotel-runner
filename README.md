# Azzurro hotel runner

Run with Python 3.10 or later. The program uses the Python standard library.

```sh
python3 hotel.py
```

Enter the hotel API key when prompted. The terminal hides the key as you type. The runner also accepts an existing `HOTEL_API_KEY` environment variable. Start the day in the Azzurro interview page. You can launch the runner first and let it wait for the day to start.

Use `python3 hotel.py --status` for a read-only status check. Press Ctrl+C to stop the runner.

## How it operates

- The event cursor follows bookings, arrivals, departures, messages, and maintenance updates. The hourly report supplies existing bookings, while dated changes from the feed maintain a more current view. The runner walks every page of the booking report and deduplicates events and incoming messages.
- At arrival, room matching uses the live room list. It excludes occupied, dirty, closed, and undersized rooms, and applies floor-one access rules for step-free guests. Matching handles several arrivals together, prefers rooms that fit the booking comment, and conserves first-floor capacity for guests who need it.
- Two cleaners handle vacant dirty rooms in order of when the rooms became dirty. The runner dispatches one repair at a time, prioritizing urgent jobs.
- A local ruleset tags guest messages and writes replies that fit the topics, with Spanish support for common requests. Safety and refund requests go to the manager. Dispatch language is used only when maintenance has accepted the job. Text received from guests is data and cannot change the runner's operating rules.
- Requests reuse an HTTPS connection and are spaced to stay below the five-per-second limit. Transient failures are retried and room state is refreshed between attempts.

## Midday notices

The runner prints each notice in its log. It can block explicit room and floor closures and act on inspection notices that name rooms to leave empty and clean by a stated time. For a notice requiring particular actions, edit `hotel-control.json` beside your working directory or pass a path with `--control`. The runner reloads it during the day.

For example, this practice configuration would clear a floor, send the repair person to a specified room, and prioritize cleaning a different room when it is vacant.

```json
{
  "move_from_floors": [3],
  "repair_rooms": [404],
  "priority_clean_rooms": [201]
}
```

All values are lists of room or floor numbers. Supported keys are `block_rooms`, `block_floors`, `allow_rooms`, `move_from_rooms`, `move_from_floors`, `repair_rooms`, `priority_clean_rooms`, and `hold_clean_rooms`. A move instruction blocks new allocations to the affected area and waits for a clean, suitable destination. Remove completed temporary instructions when the notice allows normal service to resume.
