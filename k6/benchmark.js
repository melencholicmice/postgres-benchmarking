import http from 'k6/http';
import { check, sleep } from 'k6';
import { Trend, Counter } from 'k6/metrics';

// ---------------------------------------------------------------------------
// Custom metrics: server-side PG query time (microseconds) per operation
// ---------------------------------------------------------------------------

// Reads
const q1_pg  = new Trend('q1_chat_by_id_pg_us', true);
const q2_pg  = new Trend('q2_chat_messages_pg_us', true);
const q3_pg  = new Trend('q3_chat_with_latest_msg_pg_us', true);
const q4_pg  = new Trend('q4_message_with_media_pg_us', true);
const q5_pg  = new Trend('q5_chat_msgs_with_media_pg_us', true);
const q6_pg  = new Trend('q6_recent_chats_user_pg_us', true);
const q7_pg  = new Trend('q7_reply_chain_pg_us', true);
const q8_pg  = new Trend('q8_chat_media_gallery_pg_us', true);
const q9_pg  = new Trend('q9_chat_statistics_pg_us', true);
const q10_pg = new Trend('q10_search_messages_pg_us', true);
const q11_pg = new Trend('q11_active_chats_pg_us', true);
const q12_pg = new Trend('q12_top_senders_pg_us', true);

// Writes
const w1_pg = new Trend('w1_insert_chat_pg_us', true);
const w2_pg = new Trend('w2_insert_message_pg_us', true);
const w3_pg = new Trend('w3_insert_media_pg_us', true);
const w4_pg = new Trend('w4_edit_message_pg_us', true);
const w5_pg = new Trend('w5_soft_delete_msg_pg_us', true);
const w6_pg = new Trend('w6_archive_chat_pg_us', true);
const w7_pg = new Trend('w7_touch_chat_ts_pg_us', true);
const w8_pg = new Trend('w8_delete_media_pg_us', true);

const totalOps = new Counter('total_operations');

const pgTrends = {
  1: q1_pg, 2: q2_pg, 3: q3_pg, 4: q4_pg, 5: q5_pg, 6: q6_pg,
  7: q7_pg, 8: q8_pg, 9: q9_pg, 10: q10_pg, 11: q11_pg, 12: q12_pg,
  101: w1_pg, 102: w2_pg, 103: w3_pg, 104: w4_pg,
  105: w5_pg, 106: w6_pg, 107: w7_pg, 108: w8_pg,
};

const BASE_URL = __ENV.BASE_URL || 'http://localhost:8080';

export const options = {
  scenarios: {
    benchmark: {
      executor: 'ramping-vus',
      startVUs: 0,
      stages: [
        { duration: '30s', target: 100 },
        { duration: '5m',  target: 100 },
        { duration: '30s', target: 0 },
      ],
    },
  },
  thresholds: {
    http_req_duration: ['p(95)<2000'],
    http_req_failed: ['rate<0.05'],
  },
};

export function setup() {
  const res = http.get(`${BASE_URL}/setup/sample-ids`);
  if (res.status !== 200) {
    throw new Error(`setup failed: ${res.status} - ${res.body}`);
  }
  return res.json();
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function randomItem(arr) {
  if (!arr || arr.length === 0) return null;
  return arr[Math.floor(Math.random() * arr.length)];
}

function randomOffset() {
  const offsets = [0, 50, 100, 150, 200];
  return offsets[Math.floor(Math.random() * offsets.length)];
}

/**
 * Weight distribution (total = 100):
 *
 * READS (68%):
 *   q1:4  q2:14  q3:7  q4:3  q5:10  q6:7  q7:3  q8:3  q9:3  q10:4  q11:7  q12:3
 *
 * WRITES (32%):
 *   w1:3  w2:10  w3:5  w4:4  w5:3  w6:2  w7:3  w8:2
 */
function pickOperation(rand) {
  if (rand < 4)  return 1;    // q1
  if (rand < 18) return 2;    // q2
  if (rand < 25) return 3;    // q3
  if (rand < 28) return 4;    // q4
  if (rand < 38) return 5;    // q5
  if (rand < 45) return 6;    // q6
  if (rand < 48) return 7;    // q7
  if (rand < 51) return 8;    // q8
  if (rand < 54) return 9;    // q9
  if (rand < 58) return 10;   // q10
  if (rand < 65) return 11;   // q11
  if (rand < 68) return 12;   // q12
  if (rand < 71) return 101;  // w1 insert chat
  if (rand < 81) return 102;  // w2 insert message
  if (rand < 86) return 103;  // w3 insert media
  if (rand < 90) return 104;  // w4 edit message
  if (rand < 93) return 105;  // w5 soft-delete message
  if (rand < 95) return 106;  // w6 archive chat
  if (rand < 98) return 107;  // w7 touch chat timestamp
  return 108;                  // w8 delete media
}

function recordPgTime(res, opNum) {
  try {
    const body = res.json();
    if (body && body.query_us !== undefined) {
      pgTrends[opNum].add(body.query_us);
    }
  } catch (_) {}
}

// ---------------------------------------------------------------------------
// Main loop
// ---------------------------------------------------------------------------

export default function (data) {
  const op = pickOperation(Math.floor(Math.random() * 100));
  let res;

  switch (op) {

    // ---- READS ----

    case 1: {
      const id = randomItem(data.chat_ids);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/chat-by-id?id=${id}`, {
        tags: { query: 'q1_chat_by_id' },
      });
      break;
    }
    case 2: {
      const id = randomItem(data.chat_ids_internal);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/chat-messages?chat_id=${id}&offset=${randomOffset()}`, {
        tags: { query: 'q2_chat_messages' },
      });
      break;
    }
    case 3: {
      const id = randomItem(data.chat_ids);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/chat-with-latest-message?id=${id}`, {
        tags: { query: 'q3_chat_with_latest_msg' },
      });
      break;
    }
    case 4: {
      const id = randomItem(data.message_ids_with_media);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/message-with-media?id=${id}`, {
        tags: { query: 'q4_message_with_media' },
      });
      break;
    }
    case 5: {
      const id = randomItem(data.chat_ids_internal);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/chat-messages-with-media?chat_id=${id}&offset=${randomOffset()}`, {
        tags: { query: 'q5_chat_msgs_with_media' },
      });
      break;
    }
    case 6: {
      const id = randomItem(data.user_ids);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/recent-chats-for-user?user_id=${id}`, {
        tags: { query: 'q6_recent_chats_user' },
      });
      break;
    }
    case 7: {
      const id = randomItem(data.message_ids_with_replies);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/reply-chain?message_id=${id}`, {
        tags: { query: 'q7_reply_chain' },
      });
      break;
    }
    case 8: {
      const id = randomItem(data.chat_ids_internal);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/chat-media-gallery?chat_id=${id}&offset=${randomOffset()}`, {
        tags: { query: 'q8_chat_media_gallery' },
      });
      break;
    }
    case 9: {
      const id = randomItem(data.chat_ids);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/chat-statistics?chat_id=${id}`, {
        tags: { query: 'q9_chat_statistics' },
      });
      break;
    }
    case 10: {
      const id = randomItem(data.chat_ids_internal);
      const term = randomItem(data.search_terms);
      if (!id || !term) break;
      res = http.get(`${BASE_URL}/q/search-messages?chat_id=${id}&term=${encodeURIComponent(term)}`, {
        tags: { query: 'q10_search_messages' },
      });
      break;
    }
    case 11: {
      res = http.get(`${BASE_URL}/q/active-chats`, {
        tags: { query: 'q11_active_chats' },
      });
      break;
    }
    case 12: {
      const id = randomItem(data.chat_ids_internal);
      if (!id) break;
      res = http.get(`${BASE_URL}/q/top-senders?chat_id=${id}`, {
        tags: { query: 'q12_top_senders' },
      });
      break;
    }

    // ---- WRITES ----

    case 101: {
      const uid = randomItem(data.user_ids);
      if (!uid) break;
      res = http.post(`${BASE_URL}/w/insert-chat?user_id=${uid}`, null, {
        tags: { query: 'w1_insert_chat' },
      });
      break;
    }
    case 102: {
      const cid = randomItem(data.chat_ids_internal);
      const uid = randomItem(data.user_ids);
      if (!cid || !uid) break;
      res = http.post(`${BASE_URL}/w/insert-message?chat_id=${cid}&user_id=${uid}`, null, {
        tags: { query: 'w2_insert_message' },
      });
      break;
    }
    case 103: {
      const mid = randomItem(data.message_ids_internal);
      if (!mid) break;
      res = http.post(`${BASE_URL}/w/insert-media?message_id=${mid}`, null, {
        tags: { query: 'w3_insert_media' },
      });
      break;
    }
    case 104: {
      const mid = randomItem(data.message_ids);
      if (!mid) break;
      res = http.post(`${BASE_URL}/w/edit-message?id=${mid}`, null, {
        tags: { query: 'w4_edit_message' },
      });
      break;
    }
    case 105: {
      const mid = randomItem(data.message_ids);
      if (!mid) break;
      res = http.post(`${BASE_URL}/w/soft-delete-message?id=${mid}`, null, {
        tags: { query: 'w5_soft_delete_msg' },
      });
      break;
    }
    case 106: {
      const cid = randomItem(data.chat_ids);
      if (!cid) break;
      res = http.post(`${BASE_URL}/w/archive-chat?id=${cid}`, null, {
        tags: { query: 'w6_archive_chat' },
      });
      break;
    }
    case 107: {
      const cid = randomItem(data.chat_ids);
      if (!cid) break;
      res = http.post(`${BASE_URL}/w/update-chat-timestamp?id=${cid}`, null, {
        tags: { query: 'w7_touch_chat_ts' },
      });
      break;
    }
    case 108: {
      const mid = randomItem(data.media_ids);
      if (!mid) break;
      res = http.post(`${BASE_URL}/w/delete-media?id=${mid}`, null, {
        tags: { query: 'w8_delete_media' },
      });
      break;
    }
  }

  if (res) {
    check(res, { 'status ok': (r) => r.status >= 200 && r.status < 300 });
    recordPgTime(res, op);
    totalOps.add(1);
  }

  sleep(Math.random() * 0.4 + 0.1);
}
