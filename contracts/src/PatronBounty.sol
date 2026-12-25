// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

/// @title Bounties for environments that a patron wants to exist.
///
/// A patron locks TAO for "an environment with this skill tag and at least this score".
/// Gymforge validators, who assay every environment anyway, attest which package won.
/// Once `threshold` of them name the same package and Smith, the Smith can be paid.
///
/// What the parties have to trust:
///  - The attesters are fixed at deployment. Fewer than `threshold` of them can do nothing;
///    `threshold` of them can award an open bounty to anyone, but can never touch the
///    money of a bounty that is awarded, refunded or expired.
///  - Nobody, the deployer included, can pause, upgrade or drain the contract.
///  - An unawarded bounty returns to its patron after expiry, without anyone's consent.
contract PatronBounty {
    enum Status {
        None,
        Open,
        Awarded,
        Paid,
        Refunded
    }

    struct Bounty {
        address patron;
        uint64 expiry; // last second at which it can be awarded
        uint16 minQ; // in 1/10000 of the validators' score
        Status status;
        address smith; // set when awarded
        uint256 amount;
        bytes32 skillTag;
        bytes32 epHash; // set when awarded
    }

    uint256 public constant MAX_FEE_BPS = 1_000;
    uint256 public constant MIN_DURATION = 1 hours;
    uint256 public constant MAX_DURATION = 180 days;
    /// @dev The chain keeps balances in rao; the EVM shows them with nine more decimals.
    uint256 public constant RAO = 1e9;

    /// @notice Receives the fees, which are earmarked for buying back alpha.
    address public immutable treasury;
    uint256 public immutable feeBps;
    uint256 public immutable threshold;

    address[] private _attesters;
    mapping(address => bool) public isAttester;

    Bounty[] private _bounties;
    /// @notice A package wins once: an old one cannot collect every new bounty.
    mapping(bytes32 => bool) public hasWon;
    /// @dev bounty => attester => what they voted for, and bounty => vote => count.
    mapping(uint256 => mapping(address => bytes32)) public voteOf;
    mapping(uint256 => mapping(bytes32 => uint256)) public votes;

    uint256 public fees;

    event Posted(uint256 indexed id, address indexed patron, bytes32 indexed skillTag, uint256 amount, uint16 minQ, uint64 expiry);
    event Attested(uint256 indexed id, address indexed attester, bytes32 indexed epHash, address smith, uint16 q);
    event Awarded(uint256 indexed id, bytes32 indexed epHash, address indexed smith, uint16 q);
    event Paid(uint256 indexed id, address indexed smith, uint256 amount, uint256 fee);
    event Refunded(uint256 indexed id, address indexed patron, uint256 amount);
    event FeesSent(address indexed treasury, uint256 amount);

    error BadConfig();
    error BadBounty();
    error NotAttester();
    error NotOpen();
    error NotAwarded();
    error Expired();
    error NotExpired();
    error ScoreTooLow();
    error AlreadyWon();
    error TransferFailed();

    constructor(address[] memory attesters_, uint256 threshold_, address treasury_, uint256 feeBps_) {
        // A majority, so that two different packages can never both reach the threshold.
        if (threshold_ * 2 <= attesters_.length || threshold_ > attesters_.length) revert BadConfig();
        if (treasury_ == address(0) || feeBps_ > MAX_FEE_BPS) revert BadConfig();
        for (uint256 i; i < attesters_.length; ++i) {
            address a = attesters_[i];
            if (a == address(0) || isAttester[a]) revert BadConfig();
            isAttester[a] = true;
        }
        _attesters = attesters_;
        threshold = threshold_;
        treasury = treasury_;
        feeBps = feeBps_;
    }

    /// @param skillTag The manifest's skill tag as ASCII, padded with zeros.
    /// @param minQ     Lowest acceptable score, in 1/10000.
    function postBounty(bytes32 skillTag, uint16 minQ, uint64 expiry) external payable returns (uint256 id) {
        if (msg.value == 0 || msg.value % RAO != 0 || skillTag == 0 || minQ > 10_000) revert BadBounty();
        if (expiry < block.timestamp + MIN_DURATION || expiry > block.timestamp + MAX_DURATION) revert BadBounty();
        id = _bounties.length;
        _bounties.push(Bounty(msg.sender, expiry, minQ, Status.Open, address(0), msg.value, skillTag, 0));
        emit Posted(id, msg.sender, skillTag, msg.value, minQ, expiry);
    }

    /// @notice Name the winner of a bounty. An attester may change their vote until it is awarded.
    /// @param q     The attester's own score. It must reach the minimum, but scores may differ
    ///              between attesters: novelty depends on what each validator has seen so far.
    /// @param smith Where the Smith wants to be paid; attesters check that the Smith's hotkey signed it.
    function attest(uint256 id, bytes32 epHash, address smith, uint16 q) external {
        if (!isAttester[msg.sender]) revert NotAttester();
        Bounty storage b = _open(id);
        if (block.timestamp > b.expiry) revert Expired();
        if (q < b.minQ || q > 10_000) revert ScoreTooLow();
        if (epHash == 0 || smith == address(0)) revert BadBounty();
        if (hasWon[epHash]) revert AlreadyWon();

        bytes32 vote = keccak256(abi.encode(epHash, smith));
        bytes32 before = voteOf[id][msg.sender];
        if (before == vote) return;
        if (before != 0) --votes[id][before];
        voteOf[id][msg.sender] = vote;
        uint256 count = ++votes[id][vote];
        emit Attested(id, msg.sender, epHash, smith, q);

        if (count >= threshold) {
            hasWon[epHash] = true;
            (b.status, b.epHash, b.smith) = (Status.Awarded, epHash, smith);
            emit Awarded(id, epHash, smith, q);
        }
    }

    /// @notice Pay an awarded bounty. Anyone may call it; the money only ever goes to the Smith.
    function claim(uint256 id) external {
        Bounty storage b = _get(id);
        if (b.status != Status.Awarded) revert NotAwarded();
        b.status = Status.Paid;
        uint256 fee = b.amount * feeBps / 10_000;
        fee -= fee % RAO;
        fees += fee;
        emit Paid(id, b.smith, b.amount - fee, fee);
        _send(b.smith, b.amount - fee);
    }

    /// @notice Return an unawarded bounty after it has expired. Anyone may call it.
    function refund(uint256 id) external {
        Bounty storage b = _open(id);
        if (block.timestamp <= b.expiry) revert NotExpired();
        b.status = Status.Refunded;
        emit Refunded(id, b.patron, b.amount);
        _send(b.patron, b.amount);
    }

    function sendFees() external {
        uint256 amount = fees;
        fees = 0;
        emit FeesSent(treasury, amount);
        _send(treasury, amount);
    }

    function bounty(uint256 id) external view returns (Bounty memory) {
        return _get(id);
    }

    function bountyCount() external view returns (uint256) {
        return _bounties.length;
    }

    function attesters() external view returns (address[] memory) {
        return _attesters;
    }

    function _get(uint256 id) private view returns (Bounty storage) {
        if (id >= _bounties.length) revert BadBounty();
        return _bounties[id];
    }

    function _open(uint256 id) private view returns (Bounty storage b) {
        b = _get(id);
        if (b.status != Status.Open) revert NotOpen();
    }

    /// @dev Always the last step, after the books are closed.
    function _send(address to, uint256 amount) private {
        (bool ok,) = to.call{value: amount}("");
        if (!ok) revert TransferFailed();
    }
}
