import { logger } from '../../lib/utils'; 
import axios from 'axios';
import crypto from 'crypto';

const validateSignature = (body, signature, timestamp, secret) => {
  try {
    const decodedSecret = Buffer.from(secret, 'base64');
    const hmac = crypto.createHmac('sha256', decodedSecret);
    const signatureData = `${timestamp}.${body}`;
    const computedSignature = hmac.update(signatureData).digest();
    const receivedSignature = Buffer.from(signature, 'base64');

    // Constant-time comparison; lengths must match first.
    return (
      receivedSignature.length === computedSignature.length &&
      crypto.timingSafeEqual(receivedSignature, computedSignature)
    );
  } catch (error) {
    logger.error('Error validating signature:', error);
    return false; // Reject the request if the signature can't be checked
  }
};

// Read the body exactly as it was sent, so the HMAC is computed over the same
// bytes the sender signed (re-serialising parsed JSON can change them).
const MAX_BODY_BYTES = 1024 * 1024; // same 1mb limit the body parser had

const readRawBody = (req) =>
  new Promise((resolve, reject) => {
    let data = '';
    req.setEncoding('utf8');
    req.on('data', (chunk) => {
      data += chunk;
      if (Buffer.byteLength(data) > MAX_BODY_BYTES) {
        reject(new Error('Request body too large'));
        req.destroy();
      }
    });
    req.on('end', () => resolve(data));
    req.on('error', reject);
  });

export default async function handler(req, res) {
  // Only allow POST requests
  if (req.method !== 'POST') {
    return res.status(405).json({ error: 'Method not allowed' });
  }

  try {
    logger.info('Incoming request to /api/dial:');
    logger.info(`Headers: ${JSON.stringify(req.headers)}`);

    const rawBody = await readRawBody(req);
    logger.info(`Raw body: ${rawBody}`);

    const signature = req.headers['x-pinless-signature'];
    const timestamp = req.headers['x-pinless-timestamp'];
    const hmacSecret = process.env.PINLESS_HMAC_SECRET;

    if (!hmacSecret) {
      logger.info('Skipping HMAC validation - PINLESS_HMAC_SECRET not set');
    } else if (!signature || !timestamp) {
      // A secret is configured, so unsigned requests must be rejected; otherwise
      // anyone could skip validation by leaving the signature headers out.
      logger.error('Missing x-pinless-signature or x-pinless-timestamp header');
      return res.status(401).json({
        error: 'Invalid signature',
        message: 'Missing HMAC signature'
      });
    } else {
      logger.info('Validating HMAC signature');
      if (!validateSignature(rawBody, signature, timestamp, hmacSecret)) {
        logger.error('Invalid HMAC signature');
        return res.status(401).json({
          error: 'Invalid signature',
          message: 'Invalid HMAC signature'
        });
      }
    }

    let body;
    try {
      body = JSON.parse(rawBody);
    } catch (error) {
      return res.status(400).json({ error: 'Invalid JSON body' });
    }

    // Extract request data
    const {
      Test: test,
      To,
      From,
      callId,
      callDomain,
      sipHeaders,
      dialout_settings,
      voicemail_detection,
      call_transfer
    } = body;

    // Handle test requests when a webhook is configured
    if (test === 'test') {
      logger.debug('Test request received');
      return res.status(200).json({ status: 'success', message: 'Test request received' });
    }

    // Process dialin settings
    let dialin_settings = null;
    const requiredFields = ['To', 'From', 'callId', 'callDomain'];
    
    if (requiredFields.every(field => body[field] !== undefined && body[field] !== null)) {
      dialin_settings = {
        // snake_case because pipecat expects this format
        From,
        To,
        call_id: callId, 
        call_domain: callDomain,
      };
      logger.debug(`Populated dialin_settings from request: ${JSON.stringify(dialin_settings)}`);
    }

    // Set up Daily room properties
    const daily_room_properties = {
      enable_dialout: dialout_settings !== undefined && dialout_settings !== null,
      exp: Math.floor(Date.now() / 1000) + (5 * 60), // 5 minutes from now
    };

    // Configure SIP if dialin settings are provided
    if (dialin_settings !== null) {
      const sip_config = {
        display_name: From,
        sip_mode: 'dial-in',
        num_endpoints: (call_transfer !== undefined && call_transfer !== null) ? 2 : 1,
        codecs: {"audio": ["OPUS"]},
      };
      daily_room_properties.sip = sip_config;
    }

    // Prepare payload for {service}/start API call
    const payload = {
      createDailyRoom: true,
      dailyRoomProperties: daily_room_properties,
      body: {
        dialin_settings,
        dialout_settings,
        voicemail_detection,
        call_transfer,
        sip_headers: sipHeaders,
      },
    };

    logger.debug(`Daily room properties: ${JSON.stringify(daily_room_properties)}`);

    // Get Daily API key and agent name from environment variables
    const pccApiKey = process.env.PIPECAT_CLOUD_API_KEY;
    const agentName = process.env.AGENT_NAME || 'my-first-agent';

    if (!pccApiKey) {
      throw new Error('PIPECAT_CLOUD_API_KEY environment variable is not set');
    }

    // Set up headers for Daily API call
    const headers = {
      'Authorization': `Bearer ${pccApiKey}`,
      'Content-Type': 'application/json',
    };

    const url = `https://api.pipecat.daily.co/v1/public/${agentName}/start`;
    // Don't log the headers: they hold the Pipecat Cloud API key.
    logger.debug(`Making API call to Daily: ${url} ${JSON.stringify(payload)}`);
    
    try {
      const response = await axios.post(url, payload, { headers, timeout: 30000 });
      logger.debug(`Response: ${JSON.stringify(response.data)}`);
      
      return res.status(200).json({
        status: 'success',
        data: response.data,
        room_properties: daily_room_properties,
      });
    } catch (error) {
      if (error.response) {
        // Pass through status code and error details from the Daily API
        const statusCode = error.response.status;
        const errorDetail = error.response.data || error.message;
        logger.error(`HTTP error: ${JSON.stringify(errorDetail)}`);
        return res.status(statusCode).json(errorDetail);
      } else {
        logger.error(`Request error: ${error.message}`);
        return res.status(500).json({ error: error.message });
      }
    }    
  } catch (error) {
    logger.error(`Unexpected error: ${error.message}`);
    return res.status(500).json({ error: 'Internal server error', message: error.message });
  }
}

// Turn off the body parser so the raw body can be read for HMAC validation
export const config = {
  api: {
    bodyParser: false,
  },
};
